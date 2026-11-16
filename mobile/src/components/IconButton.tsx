// A 44 pt round button holding one icon, for header actions. The label is what screen readers
// hear (the icon itself is hidden from them), so it must say what the button does.
import React from 'react';
import { Pressable } from 'react-native';

import { useTheme } from '@/theme';

import { Icon, type IconName } from './Icon';

export interface IconButtonProps {
  icon: IconName;
  label: string;
  onPress: () => void;
  testID?: string;
}

export function IconButton({ icon, label, onPress, testID }: IconButtonProps) {
  const { colors, radii, minTouchTarget } = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      onPress={onPress}
      testID={testID}
      hitSlop={4}
      style={({ pressed }) => ({
        width: minTouchTarget, height: minTouchTarget, borderRadius: radii.pill, alignItems: 'center', justifyContent: 'center',
        backgroundColor: pressed ? colors.surfaceRaised : colors.surface,
      })}
    >
      <Icon name={icon} size={20} />
    </Pressable>
  );
}
