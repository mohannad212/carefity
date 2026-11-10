// The app's native configuration (prd/08 §16). The bundle ids wait for the name's trademark
// and domain checks (O12) before M8 registers them in the stores.
import type { ExpoConfig } from 'expo/config';

const config: ExpoConfig = {
  name: 'Carefity',
  slug: 'carefity',
  // E2E-10 builds report an old version on purpose (CAREFITY_REPORTED_VERSION), so staging's
  // real version check answers 426; every other build is the release version.
  version: process.env.CAREFITY_REPORTED_VERSION ?? '0.1.0',
  orientation: 'portrait',
  userInterfaceStyle: 'automatic', // dark mode from day one (prd/08 §9)
  scheme: 'carefity', // carefity://today, carefity://coach, ... (prd/08 §2)
  runtimeVersion: { policy: 'appVersion' }, // EAS Update compatibility (U14)
  assetBundlePatterns: ['**/*'],
  ios: {
    supportsTablet: false,
    bundleIdentifier: 'com.carefity.app',
    infoPlist: {
      NSCameraUsageDescription:
        'Carefity uses the camera to photograph your meals, so it can recognise the food and estimate the portion, and for the progress check-in photos you choose to take.',
    },
  },
  android: {
    package: 'com.carefity.app',
    permissions: ['CAMERA'],
  },
  // expo-notifications: the rest timer's local notification (prd/08 §4.3); no push yet (M6).
  plugins: [
    // CAREFITY_IOS_TEAM=<id>: local device builds on a free Personal Team (no push entitlement).
    // First on purpose: entitlement mods run last-registered-first, so this runs after
    // expo-notifications has added aps-environment.
    './plugins/withPersonalTeam.js',
    'expo-secure-store', 'expo-sqlite', 'expo-localization', 'expo-notifications',
    ['expo-image-picker', { photosPermission: 'Carefity opens your photos so you can log a meal you already photographed.' }],
    // MediaPipe + Sentry linker flags; CocoaPods drops both when they conflict.
    './plugins/withMergedPodLdflags.js'],
};

export default config;
