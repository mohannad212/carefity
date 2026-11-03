// RangeSlider, FoodClassPicker and CookingMethodPicker (prd/08 §4.1, §9): each can be used three
// ways (touch, steppers or rows, the screen reader), states are announced, and targets are 44 pt.
import React from 'react';
import { StyleSheet } from 'react-native';
import { act, fireEvent } from '@testing-library/react-native';

import { CookingMethodPicker, FoodClassPicker, RangeSlider, clampToStep, valueAt } from '@/components';

import { SCHEMES, renderIn, setFontScale, touchTargets } from './helpers';

beforeEach(() => setFontScale(1));

const g = (v: number) => `${v} g`;

describe('RangeSlider', () => {
  it('snaps to the step and stays inside the range', () => {
    expect(clampToStep(183, 0, 400, 5)).toBe(185);
    expect(clampToStep(-20, 40, 400, 5)).toBe(40);
    expect(clampToStep(999, 40, 400, 5)).toBe(400);
    expect(clampToStep(42.4, 40, 400, 5)).toBe(40);
  });

  it('maps a point on the track to a value, clamped at both ends', () => {
    expect(valueAt(0, 200, 60, 360, 5)).toBe(60);
    expect(valueAt(100, 200, 60, 360, 5)).toBe(210);
    expect(valueAt(-30, 200, 60, 360, 5)).toBe(60);
    expect(valueAt(260, 200, 60, 360, 5)).toBe(360);
  });

  it('follows a drag by its position on screen, whatever child is under the finger', async () => {
    const onChange = jest.fn();
    const screen = await renderIn('light', <RangeSlider label="Portion" min={60} max={360} value={180} onChange={onChange} format={g} />);
    const trackEl = screen.getByTestId('slider-track');
    await fireEvent(trackEl, 'layout', { nativeEvent: { layout: { width: 200, height: 44, x: 0, y: 0 } } });
    const touch = (pageX: number, locationX: number) => ({
      nativeEvent: { pageX, locationX, pageY: 0, locationY: 0, touches: [], changedTouches: [], identifier: 0, timestamp: Date.now() },
      touchHistory: {
        mostRecentTimeStamp: Date.now(), numberActiveTouches: 1, indexOfSingleActiveTouch: 0,
        touchBank: [{ touchActive: true, startPageX: pageX, startPageY: 0, startTimeStamp: 0, currentPageX: pageX, currentPageY: 0,
                      currentTimeStamp: 0, previousPageX: pageX, previousPageY: 0, previousTimeStamp: 0 }],
      },
    });
    // The track's left edge is at 0 in the mock window; locationX is deliberately misleading.
    await fireEvent(trackEl, 'responderGrant', touch(150, 3));
    expect(onChange).toHaveBeenLastCalledWith(285);
  });

  it.each(SCHEMES)('is adjustable by the screen reader and reads the value with its unit (%s)', async (scheme) => {
    const onChange = jest.fn();
    const screen = await renderIn(scheme, <RangeSlider label="Portion" min={60} max={360} value={180} band={{ from: 140, to: 220 }} onChange={onChange} format={g} />);
    const track = screen.getByRole('adjustable');
    expect(track.props.accessibilityValue).toEqual({ min: 60, max: 360, now: 180, text: '180 g' });
    await fireEvent(track, 'accessibilityAction', { nativeEvent: { actionName: 'increment' } });
    await fireEvent(track, 'accessibilityAction', { nativeEvent: { actionName: 'decrement' } });
    expect(onChange.mock.calls).toEqual([[185], [175]]);
    expect(screen.getByText('180 g')).toBeTruthy();
  });

  it('steps with − and +, which stop at the ends', async () => {
    const onChange = jest.fn();
    const screen = await renderIn('light', <RangeSlider label="Portion" min={60} max={360} value={360} onChange={onChange} format={g} />);
    await fireEvent.press(screen.getByLabelText('Less Portion'));
    expect(onChange).toHaveBeenCalledWith(355);
    expect(screen.getByLabelText('More Portion').props.accessibilityState).toMatchObject({ disabled: true });
  });

  it('shades the likely range where it lies on the track', async () => {
    const screen = await renderIn('light', <RangeSlider label="Portion" min={0} max={400} value={180} band={{ from: 100, to: 300 }} onChange={jest.fn()} format={g} />);
    await act(async () => { await fireEvent(screen.getByTestId('slider-track'), 'layout', { nativeEvent: { layout: { width: 200, height: 44, x: 0, y: 0 } } }); });
    const band = StyleSheet.flatten(screen.getByTestId('slider-band').props.style);
    expect(band.left).toBe(50);
    expect(band.width).toBe(100);
  });

  it('has 44 pt targets, including the track', async () => {
    const screen = await renderIn('light', <RangeSlider label="Portion" min={0} max={400} value={180} onChange={jest.fn()} format={g} />);
    expect(touchTargets(screen)).toHaveLength(2); // the two steppers
    for (const t of touchTargets(screen)) {
      expect(t.height).toBeGreaterThanOrEqual(44);
      expect(t.width).toBeGreaterThanOrEqual(44);
    }
    expect(StyleSheet.flatten(screen.getByRole('adjustable').props.style).minHeight).toBeGreaterThanOrEqual(44);
  });
});

const candidates = [
  { label: 'falafel', display_name: 'Falafel', confidence: 0.12, source: 'model' },
  { label: 'shawarma_chicken', display_name: 'Chicken shawarma', confidence: 0.71, source: 'model' },
  { label: 'kofta', display_name: 'Kofta', confidence: 0.09, source: 'model' },
  { label: 'kebab', display_name: 'Kebab', confidence: 0.05, source: 'model' },
];

describe('FoodClassPicker', () => {
  it.each(SCHEMES)('lists the best candidates first with their confidence printed (%s)', async (scheme) => {
    const screen = await renderIn(scheme, <FoodClassPicker candidates={candidates} selected="shawarma_chicken" onSelect={jest.fn()} onSearch={jest.fn()} />);
    const radios = screen.getAllByRole('radio');
    expect(radios.map((r) => r.props.accessibilityLabel)).toEqual([
      'Chicken shawarma, 71 percent match', 'Falafel, 12 percent match', 'Kofta, 9 percent match',
    ]);
    expect(radios.map((r) => r.props.accessibilityState.checked)).toEqual([true, false, false]);
    expect(screen.getByText('71%')).toBeTruthy();
    expect(screen.queryByText('Kebab')).toBeNull();
  });

  it('selects a row, and "Something else" opens search', async () => {
    const onSelect = jest.fn();
    const onSearch = jest.fn();
    const screen = await renderIn('light', <FoodClassPicker candidates={candidates} selected={null} onSelect={onSelect} onSearch={onSearch} />);
    await fireEvent.press(screen.getByText('Falafel'));
    await fireEvent.press(screen.getByText('Something else'));
    expect(onSelect).toHaveBeenCalledWith('falafel');
    expect(onSearch).toHaveBeenCalledTimes(1);
    expect(touchTargets(screen)).toHaveLength(4); // 3 candidates + Something else
    for (const t of touchTargets(screen)) expect(t.height).toBeGreaterThanOrEqual(44);
  });
});

describe('CookingMethodPicker', () => {
  it.each(SCHEMES)('offers only the allowed methods, in order, one checked (%s)', async (scheme) => {
    const onChange = jest.fn();
    const screen = await renderIn(scheme, <CookingMethodPicker methods={['grilled', 'fried', 'air_fried', 'baked']} value="grilled" onChange={onChange} />);
    const radios = screen.getAllByRole('radio');
    expect(radios.map((r) => r.props.accessibilityLabel)).toEqual(['Grilled', 'Fried', 'Baked']);
    expect(radios[0]?.props.accessibilityState.checked).toBe(true);
    await fireEvent.press(screen.getByText('Fried'));
    expect(onChange).toHaveBeenCalledWith('fried');
    expect(touchTargets(screen)).toHaveLength(3);
    for (const t of touchTargets(screen)) expect(t.height).toBeGreaterThanOrEqual(44);
  });
});
