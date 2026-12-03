// Motion that reacts to the runs: counters that tick on the frame their event
// happened, digits that roll to a measured value, a queue-cell wipe between
// scenes, and a slow push into footage.
import React from "react";
import { AbsoluteFill, Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { C, F, levelColor } from "../brand";
import { ease } from "./motion";

// ---------------------------------------------------------------- footage
// a slow push into a shot: ambient motion, 5 % over the shot
export const PushIn: React.FC<{ children: React.ReactNode; amount?: number }> = ({ children, amount = 0.05 }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  return (
    <AbsoluteFill
      style={{
        scale: `${interpolate(frame, [0, durationInFrames], [1, 1 + amount], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
          easing: Easing.inOut(Easing.sin),
        })}`,
      }}
    >
      {children}
    </AbsoluteFill>
  );
};

// ---------------------------------------------------------------- the scene change
// the screen fills with queue cells in a wave, dark to orange, and empties
// again on the other side of the cut
export const GridWipe: React.FC = () => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const cols = 16;
  const rows = 9;
  const cw = 1920 / cols;
  const ch = 1080 / rows;
  const half = durationInFrames / 2;
  const cells = [];
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const delay = (c / cols) * half * 0.8 + (r % 2) * 0.6;
      const inU = interpolate(frame, [delay, delay + half * 0.55], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
        easing: ease,
      });
      const outU = interpolate(frame, [half + delay, half + delay + half * 0.55], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
        easing: ease,
      });
      const s = inU * (1 - outU);
      if (s <= 0.001) continue;
      cells.push(
        <div
          key={`${r}-${c}`}
          style={{
            position: "absolute",
            left: c * cw + (cw * (1 - s)) / 2,
            top: r * ch + (ch * (1 - s)) / 2,
            width: cw * s + 1,
            height: ch * s + 1,
            borderRadius: 4 * (1 - s),
            background: levelColor(2 + (c / (cols - 1)) * 11),
          }}
        />,
      );
    }
  }
  return <AbsoluteFill>{cells}</AbsoluteFill>;
};

// ---------------------------------------------------------------- numbers
// digits that roll to their value, each column landing a little after the last
export const Roll: React.FC<{ text: string; start: number; dur?: number; color?: string; size?: number }> = ({
  text,
  start,
  dur = 30,
  color = C.text,
  size = 52,
}) => {
  const frame = useCurrentFrame();
  const h = size * 1.05;
  return (
    <span style={{ display: "inline-flex", fontFamily: F.mono, fontWeight: 560, fontSize: size, color, lineHeight: 1 }}>
      {text.split("").map((ch, i) => {
        const d = Number(ch);
        if (Number.isNaN(d) || ch === " ") {
          return (
            <span key={i} style={{ height: h, display: "inline-block" }}>
              {ch === " " ? " " : ch}
            </span>
          );
        }
        const u = interpolate(frame, [start + i * 3, start + i * 3 + dur], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
          easing: ease,
        });
        const spins = 10 + d; // one full turn of the wheel, then to the digit
        const pos = u * spins;
        return (
          <span key={i} style={{ height: h, overflow: "hidden", display: "inline-block", position: "relative" }}>
            <span style={{ display: "flex", flexDirection: "column", translate: `0 ${-pos * h}px` }}>
              {Array.from({ length: 21 }, (_, k) => (
                <span key={k} style={{ height: h, display: "block" }}>
                  {k % 10}
                </span>
              ))}
            </span>
          </span>
        );
      })}
    </span>
  );
};

// ---------------------------------------------------------------- live counters over footage
export type Counter = { label: string; color: string; times: number[]; accent?: boolean };

// how many of the events have happened by run time t, and how long since the last
const at = (times: number[], t: number) => {
  let n = 0;
  let last = -1e9;
  for (const x of times) {
    if (x <= t) {
      n++;
      last = x;
    }
  }
  return { n, since: t - last };
};

// counters that tick on the frame their event happened in the run, and pop
export const Hud: React.FC<{
  runStart: number; // s into the run where this clip begins
  counters: Counter[];
  status?: { label: string; on: boolean; since: number } | null;
  corner?: "tr" | "bl";
  appear?: number;
}> = ({ runStart, counters, status, corner = "tr", appear = 6 }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = runStart + frame / fps;
  const a = interpolate(frame, [appear, appear + 12], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease });
  const pos: React.CSSProperties = corner === "tr" ? { right: 96, top: 72 } : { left: 96, bottom: 92 };
  // the border takes the colour of the latest event for a moment
  let latest: { since: number; color: string } | null = null;
  for (const c of counters) {
    const { since } = at(c.times, t);
    if (since < 0.9 && (latest === null || since < latest.since)) latest = { since, color: c.accent ? C.orange : C.red };
  }
  const flash = latest ? interpolate(latest.since, [0, 0.9], [1, 0], { extrapolateRight: "clamp" }) : 0;
  return (
    <div
      style={{
        position: "absolute",
        ...pos,
        opacity: a,
        background: "rgba(6, 16, 21, 0.88)",
        border: `${1 + 2 * flash}px solid ${latest && flash > 0.02 ? latest.color : C.lineStrong}`,
        borderRadius: 4,
        padding: "18px 26px",
        minWidth: 560,
      }}
    >
      {status ? (
        <div style={{ display: "flex", alignItems: "center", gap: 14, marginBottom: 14 }}>
          <span
            style={{
              fontFamily: F.label,
              fontWeight: 620,
              letterSpacing: "0.07em",
              textTransform: "uppercase",
              fontSize: 24,
              padding: "4px 12px",
              borderRadius: 3,
              background: status.on ? C.orange : C.red,
              color: C.bg,
            }}
          >
            {status.label}
          </span>
          <span style={{ fontFamily: F.mono, fontSize: 26, color: C.body }}>{Math.max(0, status.since).toFixed(0)} s</span>
        </div>
      ) : null}
      {counters.map((c) => {
        const { n, since } = at(c.times, t);
        const pop = interpolate(since, [0, 0.12, 0.6], [1.22, 1.22, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
        const glow = interpolate(since, [0, 0.8], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
        return (
          <div key={c.label} style={{ display: "flex", alignItems: "center", gap: 16, height: 58 }}>
            <span style={{ width: 16, height: 16, borderRadius: 3, background: c.color, flex: "none" }} />
            <span style={{ fontFamily: F.body, fontWeight: 560, fontSize: 30, color: C.text, flex: 1 }}>{c.label}</span>
            <span style={{ position: "relative", display: "inline-block", minWidth: 64, textAlign: "right" }}>
              <span
                style={{
                  fontFamily: F.mono,
                  fontWeight: 560,
                  fontSize: 44,
                  fontVariantNumeric: "tabular-nums",
                  color: glow > 0.02 ? (c.accent ? C.orange : C.red) : C.text,
                  scale: `${pop}`,
                  display: "inline-block",
                }}
              >
                {n}
              </span>
              {since < 0.9 ? (
                <span
                  style={{
                    position: "absolute",
                    right: 74,
                    top: 4,
                    fontFamily: F.mono,
                    fontWeight: 560,
                    fontSize: 34,
                    color: c.accent ? C.orange : C.red,
                    translate: `0 ${-since * 70}px`,
                    opacity: interpolate(since, [0, 0.15, 0.9], [0, 1, 0], { extrapolateRight: "clamp" }),
                  }}
                >
                  +1
                </span>
              ) : null}
            </span>
          </div>
        );
      })}
    </div>
  );
};

// is run time t inside an outage, and since when
export const linkAt = (outages: [number, number | null][], t: number) => {
  let since = t;
  for (const [a, e] of outages) {
    if (t >= a && (e === null || t < e)) return { on: false, since: t - a };
    if (e !== null && t >= e) since = t - e;
  }
  return { on: true, since };
};

// a marker stroke drawn under a word, left to right
export const Mark: React.FC<{ children: React.ReactNode; color: string; start: number }> = ({ children, color, start }) => {
  const frame = useCurrentFrame();
  const u = interpolate(frame, [start, start + 12], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease });
  return (
    <span style={{ position: "relative", display: "inline-block", color }}>
      <span style={{ position: "absolute", left: -4, bottom: 2, height: "0.32em", width: `calc(${u * 100}% + 8px)`,
        background: color, opacity: 0.28, borderRadius: 2 }} />
      <span style={{ position: "relative" }}>{children}</span>
    </span>
  );
};
