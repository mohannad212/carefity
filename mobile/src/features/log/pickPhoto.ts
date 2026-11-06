// "Choose from photos": a meal the user already photographed. The system picker (iOS 14+,
// Android's photo picker) needs no photo-library permission, so it works even when camera
// access is refused. The picked photo then takes the shutter's path (`capturePhoto`).
import * as ImagePicker from 'expo-image-picker';

import { capturePhoto } from './service';

/** Opens the picker; returns the new photo's id (its review draft's id), or null if cancelled. */
export async function pickMealPhoto(): Promise<string | null> {
  const result = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['images'], quality: 1 });
  const asset = result.canceled ? undefined : result.assets[0];
  if (!asset) return null;
  return capturePhoto({ uri: asset.uri, width: asset.width, height: asset.height });
}
