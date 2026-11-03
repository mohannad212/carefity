// Route names and their params, so navigation is typed (prd/08 §2).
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

export type AppStackParamList = {
  Home: undefined;
  Gallery: undefined;
};

export type AuthScreenProps<Name extends keyof AuthStackParamList> = NativeStackScreenProps<AuthStackParamList, Name>;
