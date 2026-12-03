// The result in short: the four machines, one line each, Quicx against RabbitMQ.
import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { C, F } from "../brand";
import { D } from "../data";
import { useIn } from "../parts/motion";
import { Roll } from "../parts/reactive";
import { Display, Label } from "../parts/type";

type Row = { what: string; quicx: string; other: string; better: "lower" | "higher" };

const ROWS = (): Row[] => [
  { what: "Sick plant patches found", quicx: `${D.rover.quicx.patches_found}`, other: `${D.rover.other.patches_found}`, better: "higher" },
  { what: "Rusty parts shipped", quicx: `${D.line.quicx.shipped_bad}`, other: `${D.line.other.shipped_bad}`, better: "lower" },
  { what: "Hot panels found with no radio", quicx: `${D.drone.quicx.found_down}`, other: `${D.drone.other.found_down}`, better: "higher" },
  { what: "Memory when idle (MB)", quicx: `${Math.round(D.burst.quicx.idle)}`, other: `${Math.round(D.burst.other.idle)}`, better: "lower" },
];

const Line: React.FC<{ row: Row; start: number; y: number }> = ({ row, start, y }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const a = useIn(start, 14);
  // RabbitMQ's number first, then Quicx's crashes in with an overshoot and a flash
  const hit = start + 22;
  const pop = spring({ frame: frame - hit, fps, config: { damping: 9, stiffness: 170, mass: 0.6 } });
  const flash = interpolate(frame, [hit, hit + 3, hit + 18], [0, 0.28, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const breathe = 1 + 0.012 * Math.sin((frame - hit) / 9) * (frame > hit + 20 ? 1 : 0);
  return (
    <div style={{ position: "absolute", left: 96, top: y, width: 1728, display: "flex", alignItems: "center", opacity: a,
      translate: `${(1 - a) * -24}px 0`, borderTop: `1px solid ${C.lineStrong}`, paddingTop: 22 }}>
      <div style={{ position: "absolute", left: 1128, top: 10, width: 330, height: 100, background: C.orange, opacity: flash, borderRadius: 4 }} />
      <div style={{ flex: 1, fontFamily: F.body, fontWeight: 560, fontSize: 46, color: C.text }}>{row.what}</div>
      <div style={{ width: 300, textAlign: "right", scale: `${(0.6 + 0.4 * pop) * breathe}`, opacity: Math.min(1, pop * 1.5),
        transformOrigin: "right center", position: "relative" }}>
        <Roll text={row.quicx} start={hit - 6} dur={14} color={C.orange} size={72} />
      </div>
      <div style={{ width: 300, textAlign: "right" }}>
        <Roll text={row.other} start={start + 4} dur={18} color={C.text} size={72} />
      </div>
    </div>
  );
};

export const Summary: React.FC = () => {
  const a = useIn(0, 16);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      <Display size={110} style={{ position: "absolute", left: 96, top: 84, opacity: a }}>The result, in short</Display>
      <div style={{ position: "absolute", left: 96, top: 250, width: 1728, display: "flex", opacity: a }}>
        <div style={{ flex: 1 }} />
        <Label size={34} style={{ width: 300, textAlign: "right", color: C.orange }}>Quicx</Label>
        <Label size={34} style={{ width: 300, textAlign: "right", color: C.text }}>RabbitMQ</Label>
      </div>
      {ROWS().map((r, i) => (
        <Line key={r.what} row={r} start={12 + i * 30} y={318 + i * 150} />
      ))}
    </AbsoluteFill>
  );
};
