// A development-only gallery of the component library (S4), so the owner can review every
// component in light and dark on a phone, the simulator or the web target
// (`carefity://gallery`, or `/gallery` on the web). It is not registered in release builds.
// The sample values below are made up, and the dev-only labels are not translated.
import React, { useState } from 'react';
import { Modal, ScrollView, StyleSheet, View } from 'react-native';

import {
  AppText, Button, CalorieRing, CookingMethodPicker, FoodClassPicker, MacroBar, RangeSlider, Screen, Sheet, StateView,
  type CookingMethod,
} from '@/components';
import { ApiError } from '@/api/errors';
import { ThemeProvider, useTheme, type ColorScheme } from '@/theme';

import { CaptureLab } from './CaptureLab';

const candidates = [
  { label: 'shawarma_chicken', display_name: 'Chicken shawarma', confidence: 0.71, source: 'model' },
  { label: 'falafel', display_name: 'Falafel wrap', confidence: 0.12, source: 'model' },
  { label: 'kofta', display_name: 'Kofta', confidence: 0.09, source: 'model' },
];
const sampleError = new ApiError({ status: 500, code: 'INTERNAL', message: '', details: {}, requestId: 'req_7f3a91c2', retryAfter: null });

export function GalleryScreen() {
  const [scheme, setScheme] = useState<ColorScheme>('light');
  return (
    <ThemeProvider scheme={scheme}>
      <Gallery scheme={scheme} onToggle={() => setScheme(scheme === 'light' ? 'dark' : 'light')} />
    </ThemeProvider>
  );
}

function Gallery({ scheme, onToggle }: { scheme: ColorScheme; onToggle: () => void }) {
  const { colors, spacing, radii } = useTheme();
  const [grams, setGrams] = useState(185);
  const [food, setFood] = useState<string | null>('shawarma_chicken');
  const [method, setMethod] = useState<CookingMethod>('grilled');
  const [sheet, setSheet] = useState(false);
  const [lab, setLab] = useState(false);
  const card = { backgroundColor: colors.surface, borderRadius: radii.md, padding: spacing.lg, gap: spacing.md };

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.xl, paddingVertical: spacing.xl }}>
        <View style={styles.row}>
          <AppText variant="title">{'Ledger'}</AppText>
          <Button variant="secondary" label={scheme === 'light' ? 'Dark' : 'Light'} onPress={onToggle} />
        </View>

        <Section title="Body capture (native module)">
          <Button block label="Open capture lab" onPress={() => setLab(true)} />
        </Section>

        <Section title="Today">
          <View style={[card, styles.today]}>
            <CalorieRing eaten={1240} target={2150} />
            <View style={{ flex: 1, gap: spacing.md, minWidth: 160 }}>
              <MacroBar macro="protein" grams={82} target={140} />
              <MacroBar macro="carbs" grams={131} target={230} />
              <MacroBar macro="fat" grams={44} target={70} />
            </View>
          </View>
          <View style={[card, styles.today]}>
            <CalorieRing eaten={2270} target={2150} size={120} />
            <View style={{ flex: 1, minWidth: 160 }}>
              <MacroBar macro="fat" grams={91} target={70} />
            </View>
          </View>
        </Section>

        <Section title="Portion">
          <View style={card}>
            <RangeSlider
              label="Portion"
              min={60}
              max={360}
              value={grams}
              band={{ from: 150, to: 230 }}
              onChange={setGrams}
              format={(v) => `${v} g`}
            />
          </View>
        </Section>

        <Section title="Food and cooking">
          <View style={card}>
            <FoodClassPicker candidates={candidates} selected={food} onSelect={setFood} onSearch={() => setSheet(true)} />
          </View>
          <View style={card}>
            <CookingMethodPicker methods={['grilled', 'fried', 'baked', 'roasted', 'boiled']} value={method} onChange={setMethod} />
          </View>
        </Section>

        <Section title="Buttons and sheet">
          <View style={[card, { flexDirection: 'row', flexWrap: 'wrap' }]}>
            <Button label="Save meal" onPress={() => setSheet(true)} />
            <Button variant="secondary" label="Edit" />
            <Button variant="ghost" label="Cancel" />
            <Button label="Saving" busy />
          </View>
        </Section>

        <Section title="States">
          <View style={card}>
            <StateView state={{ kind: 'loading' }} />
          </View>
          <View style={card}>
            <StateView state={{ kind: 'empty', title: 'Log your first meal', body: 'Take a photo of your plate and it is logged in three taps.', action: { label: 'Log a meal', onPress: () => setSheet(true) } }} />
          </View>
          <View style={card}>
            <StateView state={{ kind: 'error', error: sampleError, onRetry: () => undefined }} />
          </View>
          <View style={card}>
            <StateView state={{ kind: 'offline' }} />
          </View>
          <View style={card}>
            <StateView state={{ kind: 'locked', title: 'Adaptive target', body: 'Pro adjusts your target every week from what you ate and how your weight moved.', action: { label: 'See Pro', onPress: () => undefined } }} />
          </View>
        </Section>
      </ScrollView>

      <Modal visible={lab} animationType="slide" presentationStyle="fullScreen" onRequestClose={() => setLab(false)}>
        {lab ? <CaptureLab onClose={() => setLab(false)} /> : null}
      </Modal>

      <Sheet visible={sheet} title="Log" onClose={() => setSheet(false)}>
        <View style={{ gap: spacing.sm, paddingBottom: spacing.lg }}>
          <Button block label="Photo" onPress={() => setSheet(false)} />
          <Button block variant="secondary" label="Barcode" />
          <Button block variant="secondary" label="Search" />
        </View>
      </Sheet>
    </Screen>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  const { spacing } = useTheme();
  return (
    <View style={{ gap: spacing.md }}>
      <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">
        {title}
      </AppText>
      {children}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  today: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 24 },
});
