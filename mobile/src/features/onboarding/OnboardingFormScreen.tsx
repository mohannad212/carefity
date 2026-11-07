// The summary card, editable (prd/05 §9 step 7), which is also "Skip to the form": every field,
// pre-filled with what the chat drafted (or `GET /onboarding` when the chat never ran here), the
// body basics (height, weight, sex), and the injuries and foods the chat drafted, each to keep or
// remove. Continue goes on to the screening forms.
import React, { useEffect, useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { type ProfileIn, useMe } from '@/api/endpoints';
import { AppText, Button, Checkbox, Chips, Screen, SkeletonList, Stepper, TextField } from '@/components';
import { formatDecimal, parseDecimal } from '@/format/numbers';
import { useTheme } from '@/theme';

import { useOnboarding } from './chat';
import { type Draft, type ExclusionDraft, type InjuryDraft, onboardingApi } from './service';
import { useNext } from './useNext';

type Goal = ProfileIn['goal'];
type Experience = ProfileIn['experience'];
type Location = ProfileIn['training_location'];
type Activity = ProfileIn['activity_level'];
type Diet = NonNullable<ProfileIn['diet_pattern']>;
type Style = NonNullable<ProfileIn['coaching_style']>;
type Equipment = NonNullable<ProfileIn['equipment']>[number];

const GOALS: Goal[] = ['lose_fat', 'build_muscle', 'recomp', 'get_fit', 'maintain'];
const EXPERIENCES: Experience[] = ['none', 'beginner', 'intermediate', 'advanced'];
const LOCATIONS: Location[] = ['gym', 'home', 'both'];
const ACTIVITIES: Activity[] = ['sedentary', 'light', 'moderate', 'active', 'very_active'];
const DIETS: Diet[] = ['omnivore', 'vegetarian', 'vegan', 'pescatarian', 'halal', 'kosher', 'other'];
const STYLES: Style[] = ['gentle', 'balanced', 'direct'];
const EQUIPMENT: Equipment[] = ['dumbbells', 'kettlebell', 'bands', 'bench', 'pull_up_bar', 'barbell', 'rack', 'machines',
                                'cables', 'bike', 'rower'];

interface Form {
  goal: Goal;
  experience: Experience;
  days: number;
  minutes: number;
  location: Location;
  equipment: Equipment[];
  activity: Activity;
  diet: Diet;
  style: Style;
  height: string;
  weight: string;
  targetWeight: string;
  sex: 'female' | 'male' | 'unstated';
  injuries: InjuryDraft[];
  foods: ExclusionDraft[];
}

function fromDraft(d: Draft, height: number | null | undefined, sex: 'female' | 'male' | null | undefined): Form {
  return {
    goal: d.goal ?? 'get_fit',
    experience: d.experience ?? 'beginner',
    days: d.training_days_per_week ?? 3,
    minutes: d.session_minutes ?? 45,
    location: d.training_location ?? 'gym',
    equipment: (d.equipment ?? []) as Equipment[],
    activity: d.activity_level ?? 'light',
    diet: d.diet_pattern ?? 'omnivore',
    style: d.coaching_style ?? 'balanced',
    height: height != null ? formatDecimal(height) : '',
    weight: d.current_weight_kg != null ? formatDecimal(d.current_weight_kg) : '',
    targetWeight: d.target_weight_kg != null ? formatDecimal(d.target_weight_kg) : '',
    sex: sex ?? 'unstated',
    injuries: d.injuries ?? [],
    foods: d.food_exclusions ?? [],
  };
}

export function OnboardingFormScreen() {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const me = useMe();
  const { next, busy, failed } = useNext();
  const [form, setForm] = useState<Form | null>(null);
  const [invalid, setInvalid] = useState<Partial<Record<'height' | 'weight' | 'targetWeight', string>>>({});

  useEffect(() => {
    if (form || !me.data) return;
    const s = useOnboarding.getState();
    if (s.missing != null) {
      setForm(fromDraft(s.draft, me.data.user.height_cm, me.data.user.sex as 'female' | 'male' | null));
      return;
    }
    let live = true;
    onboardingApi.status()
      .then((status) => { if (live) setForm(fromDraft(status.draft as Draft, me.data?.user.height_cm, me.data?.user.sex as 'female' | 'male' | null)); })
      .catch(() => { if (live) setForm(fromDraft({}, me.data?.user.height_cm, me.data?.user.sex as 'female' | 'male' | null)); });
    return () => { live = false; };
  }, [form, me.data]);

  if (!form) return <Screen><View style={{ paddingVertical: spacing.lg }}><SkeletonList rows={6} /></View></Screen>;

  const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm((f) => (f ? { ...f, [key]: value } : f));
  const options = <T extends string>(values: readonly T[], group: string) =>
    values.map((value) => ({ value, label: t(`${group}.${value}`) }));

  const submit = () => {
    const height = parseDecimal(form.height);
    const weight = parseDecimal(form.weight);
    const target = form.targetWeight.trim() === '' ? null : parseDecimal(form.targetWeight);
    const problems: typeof invalid = {};
    if (height == null || height < 100 || height > 250) problems.height = t('profileForm.invalidHeight');
    if (form.weight.trim() === '') problems.weight = t('profileForm.needWeight');
    else if (weight == null || weight < 25 || weight > 350) problems.weight = t('profileForm.invalidWeight');
    if (form.targetWeight.trim() !== '' && (target == null || target < 30 || target > 300)) problems.targetWeight = t('profileForm.invalidTarget');
    setInvalid(problems);
    if (Object.keys(problems).length > 0 || height == null || weight == null) return;
    const draft = useOnboarding.getState().draft;
    useOnboarding.getState().setSummary({
      profile: {
        goal: form.goal, experience: form.experience, training_days_per_week: form.days, session_minutes: form.minutes,
        training_location: form.location, equipment: form.location === 'gym' ? [] : form.equipment,
        activity_level: form.activity, diet_pattern: form.diet, coaching_style: form.style,
        target_weight_kg: target, target_date: draft.target_date ?? null, training_weekdays: null,
      },
      heightCm: height, sex: form.sex === 'unstated' ? null : form.sex, weightKg: weight,
      injuries: form.injuries, foodExclusions: form.foods,
    });
    void next();
  };

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.xl, paddingVertical: spacing.lg }} keyboardShouldPersistTaps="handled">
        <View style={{ gap: spacing.xs }}>
          <AppText variant="title" accessibilityRole="header">{t('onboarding.formTitle')}</AppText>
          <AppText variant="body" color="onSurfaceMuted">{t('onboarding.formIntro')}</AppText>
        </View>

        <Field label={t('profileForm.goal')}>
          <Chips label={t('profileForm.goal')} options={options(GOALS, 'profileForm.goals')} value={form.goal} onChange={(v) => set('goal', v)} />
        </Field>
        <Field label={t('profileForm.experience')}>
          <Chips label={t('profileForm.experience')} options={options(EXPERIENCES, 'profileForm.experiences')} value={form.experience}
                 onChange={(v) => set('experience', v)} />
        </Field>
        <Stepper label={t('profileForm.days')} value={form.days} onChange={(v) => set('days', v ?? 1)} step={1} min={1} max={7} />
        <Stepper label={t('profileForm.minutes')} value={form.minutes} onChange={(v) => set('minutes', v ?? 15)} step={15} min={15} max={180}
                 format={(n) => t('profileForm.minutesValue', { n })} />
        <Field label={t('profileForm.location')}>
          <Chips label={t('profileForm.location')} options={options(LOCATIONS, 'profileForm.locations')} value={form.location}
                 onChange={(v) => set('location', v)} />
        </Field>
        {form.location !== 'gym' && (
          <Field label={t('profileForm.equipment')} help={t('profileForm.equipmentHelp')}>
            {EQUIPMENT.map((e) => (
              <Checkbox key={e} label={t(`profileForm.equipments.${e}`)} checked={form.equipment.includes(e)}
                        onChange={(on) => set('equipment', on ? [...form.equipment, e] : form.equipment.filter((x) => x !== e))} />
            ))}
          </Field>
        )}
        <Field label={t('profileForm.activity')}>
          <Chips label={t('profileForm.activity')} options={options(ACTIVITIES, 'profileForm.activities')} value={form.activity}
                 onChange={(v) => set('activity', v)} />
        </Field>
        <Field label={t('onboarding.diet')}>
          <Chips label={t('onboarding.diet')} options={options(DIETS, 'onboarding.diets')} value={form.diet} onChange={(v) => set('diet', v)} />
        </Field>
        <Field label={t('onboarding.style')}>
          <Chips label={t('onboarding.style')} options={options(STYLES, 'onboarding.styles')} value={form.style} onChange={(v) => set('style', v)} />
        </Field>

        <Field label={t('profileForm.body')}>
          <TextField label={t('profileForm.height')} value={form.height} onChangeText={(v) => set('height', v)}
                     keyboardType="decimal-pad" error={invalid.height ?? null} />
          <TextField label={t('profileForm.weight')} value={form.weight} onChangeText={(v) => set('weight', v)}
                     keyboardType="decimal-pad" error={invalid.weight ?? null} />
          <TextField label={t('profileForm.targetWeight')} value={form.targetWeight} onChangeText={(v) => set('targetWeight', v)}
                     keyboardType="decimal-pad" error={invalid.targetWeight ?? null} />
          <Chips label={t('profileForm.sex')} options={options(['female', 'male', 'unstated'] as const, 'profileForm.sexes')} value={form.sex}
                 onChange={(v) => set('sex', v)} />
        </Field>

        {form.injuries.length > 0 ? (
          <Field label={t('onboarding.injuries')} help={t('onboarding.injuriesHelp')}>
            {form.injuries.map((injury, i) => (
              <Kept key={`${injury.body_region}-${i}`}
                    text={t('onboarding.injury', { region: t(`onboarding.regions.${injury.body_region}`),
                                                   severity: t(`onboarding.severities.${injury.severity}`) })}
                    note={injury.note ?? null}
                    onRemove={() => set('injuries', form.injuries.filter((_, j) => j !== i))} />
            ))}
          </Field>
        ) : null}
        {form.foods.length > 0 ? (
          <Field label={t('onboarding.foods')} help={t('onboarding.foodsHelp')}>
            {form.foods.map((food, i) => (
              <Kept key={`${food.item}-${i}`} text={t('onboarding.food', { item: food.item, kind: t(`onboarding.foodKinds.${food.kind}`) })}
                    note={null} onRemove={() => set('foods', form.foods.filter((_, j) => j !== i))} />
            ))}
          </Field>
        ) : null}

        {failed ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{t('onboarding.saveError')}</AppText> : null}
        <Button block busy={busy} label={t('onboarding.continue')} onPress={submit} />
      </ScrollView>
    </Screen>
  );
}

function Kept({ text, note, onRemove }: { text: string; note: string | null; onRemove: () => void }) {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  return (
    <View style={[styles.row, { gap: spacing.md, paddingVertical: spacing.xs, borderBottomWidth: StyleSheet.hairlineWidth,
                                borderColor: colors.border }]}>
      <View style={styles.flex}>
        <AppText variant="body">{text}</AppText>
        {note ? <AppText variant="caption" color="onSurfaceMuted">{note}</AppText> : null}
      </View>
      <Button variant="ghost" label={t('onboarding.remove')} accessibilityLabel={t('onboarding.removeA11y', { item: text })} onPress={onRemove} />
    </View>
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

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  flex: { flex: 1 },
});
