// Getting a camera photo ready to send and to keep (prd/02 §5.5): JPEG, the long edge at most
// 1600 px, quality 0.85 (about 400 KB). It is moved into the app's documents folder, which the
// system doesn't clear, so a photo waiting for a connection survives until it's recognised.
import { Directory, File, Paths } from 'expo-file-system';
import { ImageManipulator, SaveFormat } from 'expo-image-manipulator';

export const LONG_EDGE = 1600;
export const QUALITY = 0.85;

export interface PreparedPhoto {
  uri: string;
  width: number;
  height: number;
}

export async function preparePhoto(uri: string, width: number, height: number, photoId: string): Promise<PreparedPhoto> {
  const context = ImageManipulator.manipulate(uri);
  if (Math.max(width, height) > LONG_EDGE) context.resize(width >= height ? { width: LONG_EDGE } : { height: LONG_EDGE });
  const image = await context.renderAsync();
  const saved = await image.saveAsync({ compress: QUALITY, format: SaveFormat.JPEG });
  const dir = new Directory(Paths.document, 'meal-photos');
  if (!dir.exists) dir.create({ intermediates: true });
  const target = new File(dir, `${photoId}.jpg`);
  new File(saved.uri).moveSync(target);
  const original = new File(uri);
  if (original.exists) original.delete();
  return { uri: target.uri, width: saved.width, height: saved.height };
}
