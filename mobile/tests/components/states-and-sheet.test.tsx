// The six screen states, Button and Sheet (prd/08 §3, §9): the right one shows, errors carry the
// request ID, the sheet always has a visible Close, and every target is 44 pt.
import React from 'react';
import { Text } from 'react-native';
import { fireEvent } from '@testing-library/react-native';

import { ApiError, NetworkError } from '@/api/errors';
import { Button, Sheet, StateView, type ScreenState } from '@/components';

import { SCHEMES, renderIn, setFontScale, textScaling, touchTargets } from './helpers';

beforeEach(() => setFontScale(1));

const apiError = new ApiError({ status: 500, code: 'INTERNAL', message: 'boom', details: {}, requestId: 'req_7f3a', retryAfter: null });

describe('StateView', () => {
  const content = <Text>{'today'}</Text>;

  it.each(SCHEMES)('shows each of the six states (%s)', async (scheme) => {
    const retry = jest.fn();
    const add = jest.fn();
    const upgrade = jest.fn();
    const cases: [ScreenState, (s: Awaited<ReturnType<typeof renderIn>>) => unknown][] = [
      [{ kind: 'loading' }, (s) => expect(s.getByLabelText('Loading')).toBeTruthy()],
      [{ kind: 'empty', title: 'Log your first meal', body: 'Take a photo.', action: { label: 'Log a meal', onPress: add } },
        async (s) => { await fireEvent.press(s.getByText('Log a meal')); expect(add).toHaveBeenCalled(); }],
      [{ kind: 'error', error: apiError, onRetry: retry },
        async (s) => { expect(s.getByText('Request ID req_7f3a')).toBeTruthy(); await fireEvent.press(s.getByText('Try again')); expect(retry).toHaveBeenCalled(); }],
      [{ kind: 'offline' }, (s) => expect(s.getByText("You're offline")).toBeTruthy()],
      [{ kind: 'locked', title: 'Adaptive target', body: 'Pro adjusts it every week.', action: { label: 'See Pro', onPress: upgrade } },
        async (s) => { await fireEvent.press(s.getByText('See Pro')); expect(upgrade).toHaveBeenCalled(); }],
      [{ kind: 'content' }, (s) => expect(s.getByText('today')).toBeTruthy()],
    ];
    for (const [state, check] of cases) {
      const screen = await renderIn(scheme, <StateView state={state}>{content}</StateView>);
      await check(screen);
      if (state.kind !== 'content') expect(screen.queryByText('today')).toBeNull();
      for (const t of touchTargets(screen)) expect(t.height).toBeGreaterThanOrEqual(44);
      await screen.unmount();
    }
  });

  it('says a network failure is a connection problem, with no request ID to show', async () => {
    const screen = await renderIn('light', <StateView state={{ kind: 'error', error: new NetworkError('offline'), onRetry: jest.fn() }} />);
    expect(screen.getByText("Can't reach Carefity")).toBeTruthy();
    expect(screen.queryByText(/Request ID/)).toBeNull();
  });
});

describe('Button', () => {
  it('is 44 pt, announces busy, and ignores presses while busy or disabled', async () => {
    const onPress = jest.fn();
    const screen = await renderIn('dark', <><Button label="Save" busy onPress={onPress} /><Button label="Delete" disabled onPress={onPress} /></>);
    const save = screen.getByLabelText('Save');
    expect(save.props.accessibilityState).toMatchObject({ busy: true, disabled: true });
    await fireEvent.press(save);
    await fireEvent.press(screen.getByLabelText('Delete'));
    expect(onPress).not.toHaveBeenCalled();
    expect(touchTargets(screen)).toHaveLength(2);
    for (const t of touchTargets(screen)) {
      expect(t.height).toBeGreaterThanOrEqual(44);
      expect(t.width).toBeGreaterThanOrEqual(44);
    }
  });
});

describe('Sheet', () => {
  it.each(SCHEMES)('has a visible Close and closes from it and from the scrim (%s)', async (scheme) => {
    const onClose = jest.fn();
    const screen = await renderIn(scheme, <Sheet visible title="Log" onClose={onClose}><Text>{'Photo'}</Text></Sheet>);
    expect(screen.getByText('Log')).toBeTruthy();
    expect(screen.getByText('Close')).toBeTruthy();
    expect(screen.getAllByLabelText('Close')).toHaveLength(1); // the scrim is hidden from screen readers
    await fireEvent.press(screen.getByLabelText('Close'));
    await fireEvent.press(screen.getByTestId('sheet-scrim', { includeHiddenElements: true }));
    expect(onClose).toHaveBeenCalledTimes(2);
    for (const t of touchTargets(screen)) expect(t.height).toBeGreaterThanOrEqual(44);
  });

  it('renders nothing while closed', async () => {
    const screen = await renderIn('light', <Sheet visible={false} title="Log" onClose={jest.fn()}><Text>{'Photo'}</Text></Sheet>);
    expect(screen.queryByText('Photo')).toBeNull();
  });
});

describe('text at 200%', () => {
  it('every component text scales with the system, up to 2x', async () => {
    setFontScale(2);
    const screen = await renderIn('light', (
      <>
        <Button label="Save" />
        <StateView state={{ kind: 'error', error: apiError, onRetry: jest.fn() }} />
        <Sheet visible title="Log" onClose={jest.fn()}><Text>{'x'}</Text></Sheet>
      </>
    ));
    const texts = textScaling(screen).filter((t) => JSON.stringify(t.text) !== '["x"]');
    expect(texts.length).toBeGreaterThan(4);
    for (const t of texts) expect(t).toMatchObject({ allow: true, max: 2 });
  });
});
