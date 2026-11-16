// The rest timer (prd/08 §4.3): it starts on its own when a set is logged, and at the end it
// plays a sound and a haptic, in the background too.
//
// The end is one local notification scheduled for that moment, with the default sound: the OS
// delivers it whether the app is in front, in the background or killed. In front, the
// notification handler plays its sound but shows no banner: the screen shows the end, with a haptic. The timer is
// an end time, not a countdown, so it stays right across backgrounding and restarts; the
// screen only redraws the remaining seconds.
import * as Haptics from 'expo-haptics';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';

import type { RestState } from '@/offline/workouts';

export interface Alarm {
  /** Schedule the end-of-rest notification; null if notifications aren't allowed. */
  schedule(seconds: number, title: string, body: string): Promise<string | null>;
  cancel(id: string): Promise<void>;
  /** The in-app haptic at the end. */
  buzz(): void;
}

export const EXTEND_SECONDS = 15;
const CHANNEL = 'rest-timer';

export class RestTimer {
  private state: RestState | null;
  private rang = false;

  constructor(
    private readonly alarm: Alarm,
    private readonly text: { title: string; body: string },
    private readonly now: () => number = Date.now,
    restored: RestState | null = null,
  ) {
    this.state = restored;
    this.rang = restored != null && restored.ends_at <= now();
  }

  get current(): RestState | null {
    return this.state;
  }

  /** Whole seconds left (0 when done), or null when no rest is running. */
  remaining(): number | null {
    if (!this.state) return null;
    return Math.max(0, Math.ceil((this.state.ends_at - this.now()) / 1000));
  }

  async start(seconds: number): Promise<RestState> {
    await this.cancelAlarm();
    this.rang = false;
    const id = await this.alarm.schedule(seconds, this.text.title, this.text.body);
    this.state = { ends_at: this.now() + seconds * 1000, seconds, notification_id: id };
    return this.state;
  }

  /** "+15 s": move the end, and the notification with it. */
  async extend(seconds = EXTEND_SECONDS): Promise<RestState | null> {
    const left = this.remaining();
    if (left == null) return null;
    if (left + seconds <= 0) { // "−15 s" past the end: the rest is over
      await this.skip();
      return null;
    }
    return this.start(left + seconds);
  }

  async skip(): Promise<void> {
    await this.cancelAlarm();
    this.state = null;
    this.rang = false;
  }

  /**
   * Called every second by the screen. Returns true once, when the rest has just ended while
   * the app is in front, and buzzes (the notification brings the sound).
   */
  tick(): boolean {
    const left = this.remaining();
    if (left == null || left > 0 || this.rang) return false;
    this.rang = true;
    this.alarm.buzz();
    return true;
  }

  private async cancelAlarm(): Promise<void> {
    const id = this.state?.notification_id;
    if (id) await this.alarm.cancel(id);
  }
}

let prepared: Promise<boolean> | null = null;

/**
 * Ask for permission (once) and set up how a rest notification shows while the app is open: it
 * doesn't. In front, the workout screen shows the end itself (and buzzes), so the banner would
 * only cover it; the sound still plays. In the background the OS shows it as usual.
 */
function prepare(): Promise<boolean> {
  prepared ??= (async () => {
    Notifications.setNotificationHandler({
      handleNotification: async () => ({ shouldShowBanner: false, shouldShowList: false, shouldPlaySound: true,
                                         shouldSetBadge: false }),
    });
    if (Platform.OS === 'android') {
      await Notifications.setNotificationChannelAsync(CHANNEL, {
        name: 'Rest timer', importance: Notifications.AndroidImportance.HIGH, sound: 'default',
        vibrationPattern: [0, 250, 150, 250],
      });
    }
    const current = await Notifications.getPermissionsAsync();
    if (current.granted) return true;
    if (!current.canAskAgain) return false;
    return (await Notifications.requestPermissionsAsync()).granted;
  })().catch(() => false);
  return prepared;
}

/** The phone's alarm: a local notification and the haptic engine. */
export const nativeAlarm: Alarm = {
  async schedule(seconds, title, body) {
    if (!(await prepare())) return null;
    try {
      return await Notifications.scheduleNotificationAsync({
        content: { title, body, sound: 'default' },
        trigger: { type: Notifications.SchedulableTriggerInputTypes.TIME_INTERVAL, seconds: Math.max(1, seconds),
                   repeats: false, channelId: CHANNEL },
      });
    } catch {
      return null; // the in-app timer and haptic still work
    }
  },
  async cancel(id) {
    await Notifications.cancelScheduledNotificationAsync(id).catch(() => undefined);
  },
  buzz() {
    void Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => undefined);
  },
};
