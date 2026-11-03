/* eslint-disable @typescript-eslint/no-require-imports -- jest.mock factories run before imports, so they require */
// Native modules with no JavaScript fallback get the mocks their packages ship for Jest.
jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('@react-native-community/netinfo', () => require('@react-native-community/netinfo/jest/netinfo-mock'));
// jest-expo's expo-crypto mock leaves the buffer unfilled; ids need real randomness, as on a phone.
jest.mock('expo-crypto', () => ({
  getRandomValues: <T extends ArrayBufferView>(array: T): T => require('crypto').webcrypto.getRandomValues(array),
}));
jest.mock('react-native-safe-area-context', () => require('react-native-safe-area-context/jest/mock').default);
