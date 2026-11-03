// Deep links (prd/08 §2). Each path names one screen; Welcome is the root for signed-out users
// and `today` the signed-in home. The gallery exists in development only. The rest of the map
// arrives with its screens.
import type { LinkingOptions } from '@react-navigation/native';

export const linking: LinkingOptions<ReactNavigation.RootParamList> = {
  prefixes: ['carefity://'],
  config: {
    screens: {
      Welcome: '',
      Tabs: { screens: { Today: 'today' } },
      History: 'history',
      Settings: 'settings',
      Privacy: 'settings/privacy',
      ...(__DEV__ ? { Gallery: 'gallery' } : {}),
    },
  },
};
