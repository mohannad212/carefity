// Route names and their params, so navigation is typed (prd/08 §2).
import type { BottomTabScreenProps } from '@react-navigation/bottom-tabs';
import type { CompositeScreenProps, NavigatorScreenParams } from '@react-navigation/native';
import type { NativeStackScreenProps } from '@react-navigation/native-stack';

export type AuthStackParamList = {
  Welcome: undefined;
  SignUp: undefined;
  AgeGate: undefined;
  Consents: undefined;
  AgeRefused: undefined;
  LogIn: { email?: string } | undefined;
  ForgotPassword: { email?: string } | undefined;
  /** Development builds only: the S4 component gallery. */
  Gallery: undefined;
};

/** The bottom tabs; the middle `+ Log` is a button that opens the Log sheet, not a screen. */
export type TabParamList = {
  Today: undefined;
  Train: undefined;
  Log: undefined;
  Coach: undefined;
  Progress: undefined;
};

/** After sign-up, until onboarding is complete (prd/08 §2, M6 S10). */
export type OnboardingStackParamList = {
  OnboardingChat: undefined;
  /** The summary card, editable; also "Skip to the form". */
  OnboardingForm: undefined;
  OnboardingScreening: { instrument: 'parq_plus' | 'ed_screen' };
  /** `planId` null when no plan could be built (`problem` says why). */
  PlanReveal: { planId: string | null; jobId: string | null; problem: string | null };
};

export type AppStackParamList = {
  Tabs: NavigatorScreenParams<TabParamList> | undefined;
  Camera: undefined;
  /** A meal draft before Save: from a photo (`photoId`) or from a food picked in search. */
  Review: { draftId: string; photoId?: string };
  /** Pick a food: for one item of a draft (`draftId` + `itemKey`), or to start a new meal. */
  FoodSearch: { draftId?: string; itemKey?: string; query?: string } | undefined;
  Barcode: undefined;
  MealEditor: { mealId: string };
  History: undefined;
  Settings: undefined;
  /** The training profile form (M5 S7; the M6 onboarding chat keeps it under Settings). */
  TrainingProfile: undefined;
  /** The workout in progress on this phone. */
  Workout: undefined;
  Privacy: undefined;
  /** A new check-in: front, side and back photos (prd/07 §4). */
  Checkin: undefined;
  /** Add an InBody result: a photo of the sheet, then the reading job (prd/07 §2). */
  InBodyUpload: undefined;
  /** Review a read sheet before confirming; `sheetUri` is the user's local photo of it. */
  InBodyReview: { id: string; sheetUri?: string };
  InBodyDetail: { id: string };
  /** Two check-ins side by side, aligned (prd/07 §4.7). */
  CheckinCompare: undefined;
  DeleteAccount: undefined;
  /** A change the coach proposed, to accept or decline (M6 S9). */
  CoachProposal: { proposalId: string };
  /** Settings → What your coach remembers. */
  CoachMemory: undefined;
  /** The birth date, after the coach paused for a suspected minor. */
  CoachAge: undefined;
  /** Swap an exercise in the active plan (Pro). */
  SwapExercise: undefined;
  /**
   * Pick an exercise from the library: to add to the session, to replace one for today (`key`),
   * or to replace a plan exercise from now on (`planExerciseId`, Pro). `currentId` ranks similar ones first.
   */
  ExercisePicker: { mode: 'add' | 'replace' | 'plan'; key?: string; planExerciseId?: string; currentId?: string };
  Gallery: undefined;
};

export type AuthScreenProps<Name extends keyof AuthStackParamList> = NativeStackScreenProps<AuthStackParamList, Name>;
export type OnboardingScreenProps<Name extends keyof OnboardingStackParamList> = NativeStackScreenProps<OnboardingStackParamList, Name>;
export type AppScreenProps<Name extends keyof AppStackParamList> = NativeStackScreenProps<AppStackParamList, Name>;
export type TabScreenProps<Name extends keyof TabParamList> = CompositeScreenProps<
  BottomTabScreenProps<TabParamList, Name>,
  NativeStackScreenProps<AppStackParamList>
>;

declare global {
  // eslint-disable-next-line @typescript-eslint/no-namespace
  namespace ReactNavigation {
    interface RootParamList extends AuthStackParamList, AppStackParamList, OnboardingStackParamList {}
  }
}
