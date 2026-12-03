// Quicx in 30 seconds (product-launch-video: problem first, product within 3 s,
// before/after as the money shot, one end card with the site's own tagline).
// 120 BPM: every cut and every hit lands on a beat (15 frames).
import React from "react";
import { AbsoluteFill, interpolate, Series, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { C, F, levelColor } from "../brand";
import { D } from "../data";
import { Clip, useIn, Words } from "../parts/motion";
import { Hud, PushIn } from "../parts/reactive";
import { Body, Display, Label } from "../parts/type";
import { counters } from "./Machines";
import { Close } from "./Outro";

export const TEASER = { hook: 4, problem: 4, rule: 5, proof: 4, end: 5 };
export const TEASER_SECONDS = TEASER.hook + TEASER.problem + TEASER.rule + 3 * TEASER.proof + TEASER.end;

const Dim: React.FC<{ amount?: number }> = ({ amount = 0.62 }) => (
  <AbsoluteFill style={{ background: `rgba(10, 23, 29, ${amount})` }} />
);

const Hook: React.FC = () => (
  <AbsoluteFill>
    <PushIn amount={0.08}>
      <Clip src="clips/line-wide.mp4" />
    </PushIn>
    <AbsoluteFill style={{ justifyContent: "flex-end", padding: "0 96px 110px" }}>
      <div style={{ background: "linear-gradient(to top, rgba(10,23,29,0.9), rgba(10,23,29,0))", position: "absolute", inset: 0, top: "45%" }} />
      <Display size={110} style={{ position: "relative" }}>
        <Words text="Same parts. Same cameras." start={6} />
      </Display>
      <Body size={54} style={{ position: "relative", color: C.text, marginTop: 18 }}>
        <Words text="One arm ships the rusty ones." start={30} step={2} />
      </Body>
    </AbsoluteFill>
    <Hud runStart={D.clips["line-wide"].start} counters={counters("line")} appear={8} />
  </AbsoluteFill>
);

// three short lines, each on its own beat
const Problem: React.FC = () => {
  const lines = ["30 photos a second come in.", "8 can be checked.", "Something must be thrown away."];
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg, justifyContent: "center", padding: "0 96px" }}>
      {lines.map((l, i) => (
        <Display key={l} size={i === 2 ? 120 : 96} style={{ color: i === 2 ? C.orange : C.text, marginTop: i ? 24 : 0 }}>
          <Words text={l} start={4 + i * 30} step={2} />
        </Display>
      ))}
    </AbsoluteFill>
  );
};

// the rule, as two trays filling with what each queue throws away
const Rule: React.FC = () => {
  const frame = useCurrentFrame();
  const n = Math.min(18, Math.max(0, Math.floor((frame - 24) / 5)));
  const tray = (bright: boolean) =>
    Array.from({ length: 18 }, (_, i) => (
      <div key={i} style={{ width: 52, height: 52, borderRadius: 6, marginRight: 10,
        background: i < n ? levelColor(bright ? 12 + (i % 4) : 1 + (i % 3)) : "transparent",
        border: i < n ? `3px solid ${C.red}` : `1px solid ${C.bg3}`,
        scale: `${i === n - 1 ? 1.15 : 1}` }} />
    ));
  const a = useIn(0, 14);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg, padding: "110px 96px" }}>
      <Display size={100} style={{ opacity: a }}>When memory is full</Display>
      <div style={{ marginTop: 70 }}>
        <Label size={34} style={{ color: C.orange }}>Quicx throws away the least important photos</Label>
        <div style={{ display: "flex", marginTop: 20 }}>{tray(false)}</div>
      </div>
      <div style={{ marginTop: 64 }}>
        <Label size={34} style={{ color: C.text }}>RabbitMQ throws away the most important photos</Label>
        <div style={{ display: "flex", marginTop: 20 }}>{tray(true)}</div>
      </div>
    </AbsoluteFill>
  );
};

// one result: the other queue's number first, then Quicx's crashes in
// a big number, with its unit smaller beside it
const Big: React.FC<{ text: string; color: string }> = ({ text, color }) => {
  const [num, ...unit] = text.split(" ");
  return (
    <div style={{ fontFamily: F.mono, fontWeight: 560, fontSize: 190, color, lineHeight: 1 }}>
      {num}
      {unit.length ? <span style={{ fontSize: 80, marginLeft: 16 }}>{unit.join(" ")}</span> : null}
    </div>
  );
};

const Proof: React.FC<{ clip?: string; crop?: [number, number, number, number]; what: string; quicx: string; other: string }> = ({ clip, crop, what, quicx, other }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const a = useIn(0, 12);
  const o = useIn(12, 12);
  const hit = 45;
  const pop = spring({ frame: frame - hit, fps, config: { damping: 9, stiffness: 180, mass: 0.6 } });
  const flash = interpolate(frame, [hit, hit + 2, hit + 10], [0, 0.16, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      {clip ? (
        <>
          <PushIn amount={0.06}><Clip src={`clips/${clip}.mp4`} crop={crop} /></PushIn>
          <Dim amount={crop ? 0.8 : 0.62} />
        </>
      ) : null}
      <AbsoluteFill style={{ background: C.orange, opacity: flash }} />
      <AbsoluteFill style={{ padding: "120px 96px", justifyContent: "center" }}>
        <Display size={92} style={{ opacity: a, translate: `0 ${(1 - a) * 20}px` }}>{what}</Display>
        <div style={{ display: "flex", gap: 160, marginTop: 60, alignItems: "flex-end" }}>
          <div style={{ opacity: o }}>
            <Label size={34} style={{ color: C.text }}>RabbitMQ</Label>
            <Big text={other} color={C.text} />
          </div>
          <div style={{ opacity: Math.min(1, pop * 1.4), scale: `${0.5 + 0.5 * pop}`, transformOrigin: "left bottom" }}>
            <Label size={34} style={{ color: C.orange }}>Quicx</Label>
            <Big text={quicx} color={C.orange} />
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

export const Teaser: React.FC = () => {
  const { fps } = useVideoConfig();
  const T = TEASER;
  return (
    <Series>
      <Series.Sequence name="Hook" durationInFrames={T.hook * fps} premountFor={fps}><Hook /></Series.Sequence>
      <Series.Sequence name="Problem" durationInFrames={T.problem * fps} premountFor={fps}><Problem /></Series.Sequence>
      <Series.Sequence name="Rule" durationInFrames={T.rule * fps} premountFor={fps}><Rule /></Series.Sequence>
      <Series.Sequence name="Rusty parts" durationInFrames={T.proof * fps} premountFor={fps}>
        <Proof clip="line-close" what="Rusty parts shipped" quicx={`${D.line.quicx.shipped_bad}`} other={`${D.line.other.shipped_bad}`} />
      </Series.Sequence>
      <Series.Sequence name="Hot panels" durationInFrames={T.proof * fps} premountFor={fps}>
        <Proof clip="drone-wide" what="Hot panels found with no radio" quicx={`${D.drone.quicx.found_down}`} other={`${D.drone.other.found_down}`} />
      </Series.Sequence>
      <Series.Sequence name="Memory" durationInFrames={T.proof * fps} premountFor={fps}>
        <Proof clip="pages" crop={[1188, 250, 700, 394]} what="Memory when idle" quicx={`${Math.round(D.burst.quicx.idle)} MB`} other={`${Math.round(D.burst.other.idle)} MB`} />
      </Series.Sequence>
      <Series.Sequence name="End" durationInFrames={T.end * fps} premountFor={fps}><Close /></Series.Sequence>
    </Series>
  );
};
