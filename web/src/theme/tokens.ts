/**
 * Design-system color tokens as literal values, for consumers that cannot read CSS variables
 * (Plotly traces and layouts take color strings, not `var(--x)`).
 *
 * Source of truth: .kiro/steering/design-system.md. The same values live as CSS variables in
 * src/index.css; tokens.test.ts fails if the three drift apart.
 */
export const COLOR_TOKENS = {
  "--bg": "#0B0B10",
  "--surface": "#15151D",
  "--surface-2": "#1E1E29",
  "--border": "#2A2A38",
  "--text": "#E8E6F0",
  "--text-muted": "#9A97AD",
  "--ecto": "#7CFFB2",
  "--ecto-dim": "#3C7A5A",
  "--tl-green": "#3DDC84",
  "--tl-yellow": "#FFC94D",
  "--tl-red": "#FF4D5E",
  "--pressure": "#8AB4FF",
  "--rate": "#C792EA",
} as const satisfies Record<`--${string}`, `#${string}`>;

export type ColorTokenName = keyof typeof COLOR_TOKENS;

/** Font stacks matching the `@theme` font tokens in src/index.css (for Plotly text). */
export const FONT_TOKENS = {
  sans: '"Inter", ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif',
  mono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
  display: '"Cinzel", "Inter", ui-serif, Georgia, serif',
} as const;
