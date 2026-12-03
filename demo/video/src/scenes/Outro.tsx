import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { C, F } from "../brand";
import { D } from "../data";
import { ease, useIn } from "../parts/motion";
import { Body, Display } from "../parts/type";

type Sample = [number, number]; // s, MB

const W = 1380;
const H = 520;
const X0 = 240;
const Y0 = 330;
const LO = 0.5;
const HI = 1024;

const ly = (mb: number) => {
  const v = Math.max(LO, Math.min(HI, mb));
  return Y0 + H - (Math.log10(v / LO) / Math.log10(HI / LO)) * H;
};

// memory under a burst, drawn from the burst run's own samples
export const Memory: React.FC = () => {
  const frame = useCurrentFrame();
  const b = D.burst;
  const q: Sample[] = b.quicx.samples;
  const o: Sample[] = b.other.samples;
  // the burst and its aftermath: the first 40 s of the run (the rest is flat)
  const t1 = Math.min(40, Math.max(q[q.length - 1][0], o[o.length - 1][0]));
  const X = (t: number) => X0 + (t / t1) * W;
  const draw = interpolate(frame, [24, 24 + 120], [0, t1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease });
  const path = (s: Sample[]) =>
    s.filter(([t]) => t <= Math.min(draw, t1)).map(([t, mb], i) => `${i ? "L" : "M"}${X(t).toFixed(1)},${ly(mb).toFixed(1)}`).join(" ");
  const a = useIn(0, 18);
  const fmt = (mb: number) => (mb < 100 ? mb.toFixed(1) : mb.toFixed(0)) + " MB";
  // three moments per line: before the burst, its peak, five seconds after it drained
  const points = (side: { idle: number; peak: number; after: number; drained_at: number }, s: Sample[]) => {
    const peak = s.reduce((m, x) => (x[1] > m[1] ? x : m), s[0]);
    return [
      { t: 2, mb: side.idle, label: `${fmt(side.idle)} before` },
      { t: peak[0], mb: side.peak, label: `${fmt(side.peak)} peak` },
      { t: Math.min(t1 - 1, side.drained_at + 5), mb: side.after, label: `${fmt(side.after)} after` },
    ];
  };
  const series = [
    // where each label sits: above or below its point, so no two collide
    { name: "RabbitMQ", color: C.text, line: C.other, pts: points(b.other, o), place: ["below", "above", "below"] },
    { name: "Quicx", color: C.orange, line: C.orange, pts: points(b.quicx, q), place: ["below", "above", "below"] },
  ];
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      <div style={{ position: "absolute", left: 96, top: 92, opacity: a }}>
        <Display size={96}>Quicx gives memory back</Display>
        <Body size={44} style={{ marginTop: 14, maxWidth: 1500 }}>
          {b.tasks.toLocaleString("en-US")} tasks arrive at once, then get done. Memory used:
        </Body>
      </div>
      <svg width={1920} height={1080} style={{ position: "absolute", left: 0, top: 0, opacity: a }}>
        {[1, 10, 100, 1000].map((mb) => (
          <g key={mb}>
            <line x1={X0} x2={X0 + W} y1={ly(mb)} y2={ly(mb)} stroke={C.lineStrong} strokeWidth={1.5} />
            <text x={X0 - 24} y={ly(mb) + 10} textAnchor="end" fill={C.dim} fontFamily={F.mono} fontSize={28}>
              {mb < 1000 ? `${mb} MB` : "1 GB"}
            </text>
          </g>
        ))}
        {series.map((sr) => (
          <path key={sr.name} d={path(sr.name === "Quicx" ? q : o)} fill="none" stroke={sr.line} strokeWidth={5} strokeLinejoin="round" />
        ))}
        {series.map((sr) =>
          sr.pts.map((p, i) => {
            const show = interpolate(draw, [p.t, p.t + 1.5], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
            if (show <= 0) return null;
            const x = X(p.t);
            const y = ly(p.mb);
            return (
              <g key={`${sr.name}-${i}`} opacity={show}>
                <circle cx={x} cy={y} r={9 * show} fill={sr.line} stroke={C.bg} strokeWidth={3} />
                <text x={i === 2 ? x + 14 : x} y={sr.place[i] === "above" ? y - 24 : y + 48}
                  textAnchor={i === 1 ? "middle" : "start"} fill={sr.color}
                  fontFamily={F.mono} fontWeight={560} fontSize={32}>
                  {p.label}
                </text>
              </g>
            );
          }),
        )}
        {series.map((sr) => (
          <text key={`n-${sr.name}`} x={X0 + W + 16} y={ly(sr.pts[2].mb) + 10} fill={sr.color} fontFamily={F.body}
            fontWeight={560} fontSize={36} opacity={interpolate(draw, [t1 * 0.9, t1], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" })}>
            {sr.name}
          </text>
        ))}
        <text x={X0} y={Y0 + H + 50} fill={C.dim} fontFamily={F.mono} fontSize={28}>0 s</text>
        <text x={X0 + W} y={Y0 + H + 50} textAnchor="end" fill={C.dim} fontFamily={F.mono} fontSize={28}>
          {Math.round(t1)} s
        </text>
      </svg>
    </AbsoluteFill>
  );
};

// the end card (frame-logo-outro): the logo wipes in through a mask and settles,
// one shimmer crosses it, then the site's own tagline and where to find it
export const Close: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const reveal = interpolate(frame, [4, 26], [0, 100], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease });
  const settle = spring({ frame: frame - 4, fps, config: { damping: 14, stiffness: 90 } });
  const shine = interpolate(frame, [26, 44], [-30, 130], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const tag = useIn(30, 16);
  const links = useIn(44, 16);
  const foot = useIn(56, 16);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg, alignItems: "center", justifyContent: "center" }}>
      <div style={{ position: "relative", scale: `${1.08 - 0.08 * settle}`, clipPath: `inset(0 ${100 - reveal}% 0 0)` }}>
        <Img src={staticFile("quicx-logo.svg")} style={{ height: 190, width: "auto", display: "block" }} />
        <div style={{ position: "absolute", inset: 0, pointerEvents: "none", mixBlendMode: "overlay",
          background: `linear-gradient(105deg, rgba(255,255,255,0) ${shine - 12}%, rgba(255,255,255,0.75) ${shine}%, rgba(255,255,255,0) ${shine + 12}%)` }} />
      </div>
      <div style={{ marginTop: 56, opacity: tag, translate: `0 ${(1 - tag) * 18}px` }}>
        <Display size={64} style={{ textAlign: "center" }}>Keeps the valuable work when memory is full</Display>
      </div>
      <div style={{ marginTop: 40, display: "flex", gap: 40, alignItems: "baseline", opacity: links, translate: `0 ${(1 - links) * 14}px` }}>
        <span style={{ fontFamily: F.mono, fontWeight: 560, fontSize: 50, color: C.orange }}>quicx.dev</span>
        <span style={{ fontFamily: F.mono, fontSize: 38, color: C.body }}>github.com/anastassow/Quicx</span>
      </div>
      <Body size={30} style={{ position: "absolute", bottom: 72, color: C.dim, opacity: foot, textAlign: "center" }}>
        Robots simulated in MuJoCo · real Quicx and RabbitMQ {D.rabbit_version} · every number from the runs
      </Body>
    </AbsoluteFill>
  );
};
