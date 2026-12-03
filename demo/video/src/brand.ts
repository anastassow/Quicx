// The Quicx brand, from quicx.dev (client/src/app/globals.css): one teal-ink
// ground, hairline rules, Quicx orange as the only accent, red only for loss.
// Type: Archivo in three voices (condensed display, semi-condensed caps label,
// reading text) and JetBrains Mono for numbers and code only.
import { loadFont } from "@remotion/fonts";
import { staticFile } from "remotion";

export const C = {
  bg: "#0a171d",
  bg2: "#0e1e25",
  bg3: "#132730",
  well: "#061015",
  line: "rgba(190, 222, 236, 0.085)",
  lineStrong: "rgba(190, 222, 236, 0.16)",
  text: "#edf2f5",
  body: "#c3ced5",
  muted: "#a1b0b9",
  dim: "#7f909a",
  orange: "#ff5700",
  orangeBright: "#ff7a33",
  orangeDeep: "#c94401",
  red: "#f26b5b",
  other: "#a1b0b9",
} as const;

export const F = {
  display: "QuicxDisplay",
  label: "QuicxLabel",
  body: "QuicxBody",
  mono: "QuicxMono",
} as const;

const fonts: [string, string, string][] = [
  [F.display, "fonts/Archivo-Display.ttf", "860"],
  [F.label, "fonts/Archivo-Label.ttf", "620"],
  [F.body, "fonts/Archivo-Regular.ttf", "400"],
  [F.body, "fonts/Archivo-Medium.ttf", "560"],
  [F.mono, "fonts/JetBrainsMono-Regular.ttf", "400"],
  [F.mono, "fonts/JetBrainsMono-Medium.ttf", "560"],
];

export const fontsReady = Promise.all(
  fonts.map(([family, file, weight]) =>
    loadFont({ family, url: staticFile(file), weight, display: "block" }),
  ),
);

// value levels 0..15, cool to hot, as the dashboards draw them (theme.py)
const STOPS: [number, [number, number, number]][] = [
  [0, [0x1c, 0x35, 0x40]],
  [6, [0x4a, 0x3a, 0x33]],
  [10, [0xc9, 0x44, 0x01]],
  [13, [0xff, 0x57, 0x00]],
  [15, [0xff, 0xc9, 0xa8]],
];

export const levelColor = (level: number): string => {
  const l = Math.max(0, Math.min(15, level));
  for (let i = 0; i < STOPS.length - 1; i++) {
    const [l0, c0] = STOPS[i];
    const [l1, c1] = STOPS[i + 1];
    if (l <= l1) {
      const t = (l - l0) / (l1 - l0);
      const c = c0.map((v, k) => Math.round(v + (c1[k] - v) * t));
      return `rgb(${c[0]}, ${c[1]}, ${c[2]})`;
    }
  }
  return "rgb(255, 201, 168)";
};

// one easing for every arrival: exponential ease-out, no bounce
export const EASE_OUT = [0.16, 1, 0.3, 1] as const;

export const SAFE = { x: 96, y: 100 } as const;
