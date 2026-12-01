// @vitest-environment node
// Reads files from disk only; jsdom's URL class is not accepted by node:fs, so run under Node.
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import { COLOR_TOKENS, type ColorTokenName } from "./tokens";

const designSystemMd = readFileSync(
  new URL("../../../.kiro/steering/design-system.md", import.meta.url),
  "utf8",
);
const indexCss = readFileSync(new URL("../index.css", import.meta.url), "utf8");

/** `| \`--bg\` | \`#0B0B10\` | ... |` rows of the design-system token table. */
function steeringTokens(): Map<string, string> {
  const rows = designSystemMd.matchAll(/^\|\s*`(--[a-z0-9-]+)`\s*\|\s*`(#[0-9A-Fa-f]{6})`\s*\|/gm);
  return new Map([...rows].map(([, name, value]) => [name!, value!.toUpperCase()]));
}

/** `--name: #RRGGBB;` declarations inside the first `:root { ... }` block of index.css. */
function cssRootTokens(): Map<string, string> {
  const root = /:root\s*\{([^}]*)\}/.exec(indexCss)?.[1] ?? "";
  const decls = root.matchAll(/(--[a-z0-9-]+)\s*:\s*(#[0-9A-Fa-f]{6})\s*;/g);
  return new Map([...decls].map(([, name, value]) => [name!, value!.toUpperCase()]));
}

/** WCAG 2.x relative luminance of a #RRGGBB color. */
function luminance(hex: string): number {
  const channel = (offset: number) => {
    const c = Number.parseInt(hex.slice(offset, offset + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
}

function contrastRatio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

describe("design tokens", () => {
  const steering = steeringTokens();

  it("reads the full token table from design-system.md", () => {
    expect(steering.size).toBe(13);
  });

  it("defines every design-system token in tokens.ts with the same value, and nothing else", () => {
    const ts = new Map(
      Object.entries(COLOR_TOKENS).map(([name, value]) => [name, value.toUpperCase()]),
    );
    expect(ts).toEqual(steering);
  });

  it("defines every design-system token as a CSS variable on :root with the same value", () => {
    expect(cssRootTokens()).toEqual(steering);
  });

  it("maps every token to a named Tailwind color (bg-ecto, text-text-muted, ...)", () => {
    for (const name of steering.keys()) {
      const bare = name.slice(2);
      expect(indexCss).toContain(`--color-${bare}: var(${name});`);
    }
  });

  it("declares Inter, JetBrains Mono and a display font, and a tabular-figure num utility", () => {
    expect(indexCss).toMatch(/--font-sans:\s*"Inter"/);
    expect(indexCss).toMatch(/--font-mono:\s*"JetBrains Mono"/);
    expect(indexCss).toMatch(/--font-display:/);
    expect(indexCss).toMatch(/@utility num\s*\{[^}]*font-variant-numeric:\s*tabular-nums/);
  });

  it("disables animation and transitions under prefers-reduced-motion", () => {
    const block = /@media \(prefers-reduced-motion: reduce\)\s*\{([\s\S]*?)\n\}/.exec(indexCss)?.[1];
    expect(block).toBeDefined();
    expect(block).toMatch(/animation:\s*none\s*!important/);
    expect(block).toMatch(/transition:\s*none\s*!important/);
  });

  it.each<[ColorTokenName, ColorTokenName]>([
    ["--text", "--bg"],
    ["--text", "--surface"],
    ["--text", "--surface-2"],
    ["--text-muted", "--bg"],
    ["--text-muted", "--surface"],
    ["--text-muted", "--surface-2"],
  ])("%s on %s meets the 4.5:1 body-text contrast", (fg, bg) => {
    expect(contrastRatio(COLOR_TOKENS[fg], COLOR_TOKENS[bg])).toBeGreaterThanOrEqual(4.5);
  });
});
