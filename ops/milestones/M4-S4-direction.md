# M4 S4: design direction (for the owner's choice)

Status: **proposed, waiting for the owner.** Nothing in `mobile/src/theme` changes until one
direction is chosen. The choice then becomes the S4 tokens (prd/08 §9) and the component work.

## What every direction keeps (fixed by the PRD)

- Macro colours keep their meaning: protein blue, carbs amber, fat pink (prd/08 §9). The accent
  therefore can't be blue, amber, pink or red (red is `danger`).
- Light and dark from day one, semantic tokens only, no hex outside `src/theme` (lint rule).
- Spacing 4/8/12/16/24/32, radii 8/12/20, motion 120/200/320 ms, a six-step type scale.
- WCAG 2.2 AA, 44 pt targets, text to 200% without clipping, colour never the only signal
  (every macro bar also prints grams).
- No body praise or judgement, no fake urgency, no confirm-shaming (prd/08 §9, prd/07 B9).
- All fonts are OFL on Google Fonts, so they load with `expo-font` and ship in the bundle.

## The read

A paid personal trainer ($12.99) that people open several times a day to log food and sets.
The screens are mostly numbers; some are sensitive (body photos, the eating-disorder screen).
So: calm, data-first, honest numbers. Not "gym energy" (orange, condensed caps, hype), which
the ui-ux-pro-max database suggested for "fitness" and which fits badly next to an ED screen.

## Direction A: Ledger (recommended)

- **Feel:** a well-kept training notebook. Numbers are the hero, set in tabular figures.
  Grouping by space and hairlines, few cards. Light-first, dark is a full equal.
- **Type:** Geist (UI) + Geist Mono (every number: kcal, grams, sets, kg).
- **Colour:** cool graphite neutrals; one accent, ink emerald.
  - light: background `#F2F4F3`, surface `#FFFFFF`, text `#111614`, muted `#59625E`,
    accent `#0A7450` (white text on it: 5.8:1; as text on every light surface: at least 4.8:1). It was `#0B7A55`, which measured 4.4:1 on the sunken surface, so the S4 contrast test moved it one step darker
  - dark: background `#0C0F0E`, surface `#151A18`, text `#EEF2F0`, muted `#9AA39F`,
    accent `#3DD9A0` (dark text on it)
- **Shape:** radius 12 for surfaces, 8 for inputs, pill only for chips.
- **Motion:** low. The ring fills on change (320 ms), sheets 200 ms, presses scale 0.98.
- **Why recommended:** it suits the content (numbers), it stays neutral on the sensitive
  screens, and it reads as a paid tool rather than a free tracker. It is also clearly not
  the GP2 look (GP2 is dark cards on near-black with a bright green), which S1b needs.

## Direction B: Night shift

- **Feel:** dark-first, sporty, high contrast; big expanded numerals. Strongest on the
  Train tab and workout sessions.
- **Type:** Archivo (expanded width for numbers, normal width for text).
- **Colour:** near-black `#0B0C0A`, surface `#161814`, text `#F1F3EC`; accent lime `#C6F24E`
  with dark text. Light mode uses the lime as a fill with dark text, and `#4D6B00` for
  accent text.
- **Shape:** radius 20, pill buttons.
- **Risk:** closest to the GP2 look and to "gym" apps; the lime is loud on body-photo and
  ED screens, which would need a quieter override.

## Direction C: Clinic calm

- **Feel:** soft, reassuring, health-service. Generous space, larger radii, gentle copy.
- **Type:** Plus Jakarta Sans throughout, tabular figures on.
- **Colour:** background `#F5F8F8`, text `#12302F`, accent deep teal `#0F766E`;
  dark: `#0B1514`, accent `#2DD4BF`.
- **Shape:** radius 20 everywhere.
- **Risk:** safe but generic (it is the database's "healthcare app" palette); the coach can
  feel like a clinic rather than a trainer.

## Tools used

design-taste-frontend (brief read, anti-default rules, dials 5/4/5), ui-ux-pro-max (design
system, palette, type and React Native searches). 21st.dev was checked but its catalogue is
React for the web (shadcn/Tailwind), so it can't supply React Native components; it can still
be used to sketch layouts before they are built natively.

## After the choice

1. Replace `palette` and `colors` in `src/theme/tokens.ts`; add type, spacing, radii,
   elevation and motion tokens; load the fonts.
2. Build the components in prd/08 §9 order, starting with `CalorieRing`, `MacroBar`,
   `RangeSlider`, `FoodClassPicker`, `CookingMethodPicker`, the six screen states and sheets.
3. Gates for S4: component tests, both modes, 44 pt targets, 200% text.
