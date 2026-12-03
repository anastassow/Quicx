import React from "react";
import { C, F } from "../brand";

type P = { children: React.ReactNode; style?: React.CSSProperties };

// the site's display voice: condensed, black, uppercase, tight
export const Display: React.FC<P & { size?: number }> = ({ children, style, size = 120 }) => (
  <div
    style={{
      fontFamily: F.display,
      fontWeight: 860,
      fontSize: size,
      lineHeight: 0.9,
      letterSpacing: "-0.006em",
      wordSpacing: "0.07em",
      textTransform: "uppercase",
      color: C.text,
      textWrap: "balance",
      ...style,
    }}
  >
    {children}
  </div>
);

// the caps label: semi-condensed, semibold, tracked
export const Label: React.FC<P & { size?: number }> = ({ children, style, size = 28 }) => (
  <div
    style={{
      fontFamily: F.label,
      fontWeight: 620,
      fontSize: size,
      lineHeight: 1.2,
      letterSpacing: "0.07em",
      textTransform: "uppercase",
      color: C.muted,
      ...style,
    }}
  >
    {children}
  </div>
);

export const Body: React.FC<P & { size?: number; weight?: number }> = ({ children, style, size = 44, weight = 400 }) => (
  <div
    style={{
      fontFamily: F.body,
      fontWeight: weight,
      fontSize: size,
      lineHeight: 1.3,
      color: C.body,
      textWrap: "pretty",
      ...style,
    }}
  >
    {children}
  </div>
);

export const Mono: React.FC<P & { size?: number; weight?: number }> = ({ children, style, size = 44, weight = 560 }) => (
  <span
    style={{
      fontFamily: F.mono,
      fontWeight: weight,
      fontSize: size,
      fontVariantNumeric: "tabular-nums",
      color: C.text,
      ...style,
    }}
  >
    {children}
  </span>
);
