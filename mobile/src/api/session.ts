// Where the session lives (prd/02 §4.1): the access token in memory only, the refresh token in
// the OS keychain/keystore through expo-secure-store, never in AsyncStorage or the query cache.
// The device id is made once per install and identifies `identity.device` (prd/02 §2.2).
import Constants from 'expo-constants';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

import { newId } from './ids';

export interface Tokens {
  access_token: string;
  refresh_token: string;
  access_expires_at: string;
}

export interface SessionStore {
  accessToken(): string | null;
  refreshToken(): Promise<string | null>;
  save(tokens: Tokens): Promise<void>;
  clear(): Promise<void>;
}

export interface DeviceInfo {
  id: string;
  platform: 'ios' | 'android';
  appVersion: string;
}

const REFRESH_KEY = 'carefity.refresh_token';
const DEVICE_KEY = 'carefity.device_id';

export function createSecureSession(): SessionStore {
  let access: string | null = null;
  return {
    accessToken: () => access,
    refreshToken: () => SecureStore.getItemAsync(REFRESH_KEY),
    async save(tokens) {
      await SecureStore.setItemAsync(REFRESH_KEY, tokens.refresh_token);
      access = tokens.access_token;
    },
    async clear() {
      access = null;
      await SecureStore.deleteItemAsync(REFRESH_KEY);
    },
  };
}

let device: Promise<DeviceInfo> | null = null;

/** This install's device id, platform and app version; the id is created on first use. */
export function deviceInfo(): Promise<DeviceInfo> {
  device ??= (async () => {
    let id = await SecureStore.getItemAsync(DEVICE_KEY);
    if (!id) {
      id = newId();
      await SecureStore.setItemAsync(DEVICE_KEY, id);
    }
    return {
      id,
      platform: Platform.OS === 'android' ? 'android' : 'ios',
      appVersion: Constants.expoConfig?.version ?? '0.0.0',
    };
  })();
  return device;
}
