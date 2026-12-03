import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { C, F } from "../brand";
import { useIn } from "./motion";
import { Roll } from "./reactive";
import { Body, Display, Label } from "./type";

export type Row = {
  name: string; // what is measured, as a sentence fragment
  quicx: number;
  other: number;
  max: number; // the bar's full length: the total it is out of
  unit?: "%" | "count" | "s";
  of?: number; // shown as "x of N"
  digits?: number;
};

const Bar: React.FC<{ who: string; value: number; max: number; color: string; start: number; row: Row; text: string }> = ({
  who,
  value,
  max,
  color,
  start,
  row,
  text,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const hero = color === C.orange;
  // the other queue's bar slides in; Quicx's then crashes in with a little overshoot
  const ease = useIn(start, 30);
  const sp = spring({ frame: frame - start, fps, config: { damping: 11, stiffness: 140, mass: 0.7 } });
  const u = hero ? sp : ease;
  const w = Math.max(0, Math.min(1.04, (value / Math.max(max, 1e-9)) * u)) * 980;
  const flash = hero ? interpolate(frame, [start, start + 3, start + 16], [0, 0.32, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }) : 0;
  // Quicx's number pulses once when its bar lands
  const land = start + 10;
  const pulse = color === C.orange
    ? interpolate(frame, [land, land + 5, land + 16], [1, 1.14, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" })
    : 1;
  return (
    <div style={{ display: "flex", alignItems: "center", height: 64, position: "relative" }}>
      {flash > 0 ? (
        <div style={{ position: "absolute", left: -24, right: -24, top: 4, bottom: 4, background: C.orange, opacity: flash, borderRadius: 4 }} />
      ) : null}
      <div style={{ width: 300, fontFamily: F.body, fontWeight: 560, fontSize: 36, color: text }}>{who}</div>
      <div style={{ width: 980, height: 18, background: C.well, borderRadius: 3, position: "relative" }}>
        <div style={{ position: "absolute", left: 0, top: 0, height: 18, width: w, background: color, borderRadius: 3 }} />
      </div>
      <div style={{ marginLeft: 36, fontSize: 52, fontWeight: 560, color: text, display: "flex", alignItems: "baseline", gap: 12,
        scale: `${pulse}`, transformOrigin: "left center" }}>
        <Roll text={value.toFixed(row.digits ?? 0) + (row.unit === "%" ? "%" : row.unit === "s" ? " s" : "")} start={start} dur={30} color={text} size={52} />
        {row.of !== undefined ? (
          <span style={{ fontFamily: F.mono, fontSize: 32, color: C.muted }}>of {row.of}</span>
        ) : null}
      </div>
    </div>
  );
};

// a machine's result: its name, one sentence, and two or three measured
// comparisons, each as two bars that grow to their values
export const Compare: React.FC<{
  title: string;
  line: string;
  rows: Row[];
  otherName: string;
  footer: string;
}> = ({ title, line, rows, otherName, footer }) => {
  const a = useIn(0, 18);
  const f = useIn(30 + rows.length * 34, 18);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg, padding: "92px 96px" }}>
      <div style={{ opacity: a }}>
        <Display size={96} style={{ maxWidth: 1650 }}>{title}</Display>
        {line ? <Body size={44} style={{ marginTop: 18, maxWidth: 1500 }}>{line}</Body> : null}
      </div>
      <div style={{ marginTop: 56, display: "flex", flexDirection: "column", gap: 40 }}>
        {rows.map((r, i) => (
          <RowView key={r.name} row={r} start={16 + i * 34} otherName={otherName} />
        ))}
      </div>
      <Label size={26} style={{ position: "absolute", left: 96, bottom: 72, color: C.dim, opacity: f }}>
        {footer}
      </Label>
    </AbsoluteFill>
  );
};

const RowView: React.FC<{ row: Row; start: number; otherName: string }> = ({ row, start, otherName }) => {
  const a = useIn(start, 16);
  return (
    <div style={{ opacity: a }}>
      <Body size={40} style={{ color: C.text, marginBottom: 10 }}>
        {row.name}
      </Body>
      <Bar who="Quicx" value={row.quicx} max={row.max} color={C.orange} start={start + 26} row={row} text={C.orange} />
      <Bar who={otherName} value={row.other} max={row.max} color={C.other} start={start + 4} row={row} text={C.text} />
    </div>
  );
};
