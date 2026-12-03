// The finish on every frame (remotion-motion-graphics: background, content,
// grade, grain, vignette): a slow ambient light under the content, and film
// grain and a vignette over it. All three stay faint: the brand's ink ground
// must still read as flat at a glance.
import React from "react";
import { AbsoluteFill, useCurrentFrame } from "remotion";

// two faint pools of light drifting over everything, blended as a grade (screen)
export const Ambient: React.FC = () => {
  const f = useCurrentFrame();
  const a = 50 + 18 * Math.sin(f / 30 / 3.1);
  const b = 40 + 14 * Math.cos(f / 30 / 4.3);
  const c = 70 + 16 * Math.sin(f / 30 / 5.7 + 1);
  return (
    <AbsoluteFill
      style={{
        pointerEvents: "none",
        mixBlendMode: "screen",
        background:
          `radial-gradient(ellipse 60% 70% at ${a}% ${b}%, rgba(19, 39, 48, 0.9) 0%, rgba(19, 39, 48, 0) 70%),` +
          `radial-gradient(ellipse 45% 55% at ${c}% ${100 - b}%, rgba(201, 68, 1, 0.07) 0%, rgba(201, 68, 1, 0) 70%)`,
      }}
    />
  );
};

const NOISE =
  "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='240' height='240'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='240' height='240' filter='url(%23n)' opacity='0.6'/%3E%3C/svg%3E\")";

// grain that moves every frame, like film, and a soft vignette
export const Finish: React.FC = () => {
  const f = useCurrentFrame();
  return (
    <>
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          backgroundImage: NOISE,
          backgroundSize: "240px",
          backgroundPosition: `${(f * 37) % 240}px ${(f * 61) % 240}px`,
          opacity: 0.07,
          mixBlendMode: "overlay",
        }}
      />
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          background: "radial-gradient(ellipse at center, rgba(0,0,0,0) 58%, rgba(0, 6, 9, 0.34) 100%)",
        }}
      />
    </>
  );
};
