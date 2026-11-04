// Every user-facing string goes through i18next (prd/08 U8); a lint rule forbids literal text
// in JSX. English at launch; numbers and dates go through Intl with the device locale.
import { getLocales } from 'expo-localization';
import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

import en from './en.json';

export const resources = { en: { translation: en } } as const;

void i18n.use(initReactI18next).init({
  resources,
  lng: 'en',
  fallbackLng: 'en',
  interpolation: { escapeValue: false }, // React already escapes
  returnNull: false,
});

/** The device's own locale for Intl formatting, whatever language the strings are in. */
export function deviceLocale(): string {
  return getLocales()[0]?.languageTag ?? 'en';
}

export default i18n;

/** The device's region (ISO 3166, e.g. "DE"), or null when the system doesn't say. */
export function deviceRegion(): string | null {
  return getLocales()[0]?.regionCode ?? null;
}
