import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { C, F, levelColor } from "../brand";
import { D } from "../data";
import { Clip, ease, useIn, Words } from "../parts/motion";
import { PushIn } from "../parts/reactive";
import { Body, Display, Label } from "../parts/type";

// the open: real footage first, no words for a moment
export const Open: React.FC = () => {
  const u = useIn(48, 14);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      <PushIn amount={0.06}>
        <Clip src="clips/open.mp4" />
      </PushIn>
      <AbsoluteFill style={{ justifyContent: "flex-end" }}>
        <div
          style={{
            background: `linear-gradient(to top, ${C.bg} 0%, rgba(10, 23, 29, 0.8) 55%, rgba(10, 23, 29, 0) 100%)`,
            padding: "160px 96px 92px 96px",
            opacity: u,
          }}
        >
          <Body size={52} style={{ color: C.text, maxWidth: 1500 }}>
            <Words text="This robot arm just threw out a rusty part. It knew in time." start={52} step={2} />
          </Body>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// a line of the headline rising out of its own mask (quicx.dev's .line-mask)
const MaskLine: React.FC<{ children: React.ReactNode; delay: number }> = ({ children, delay }) => {
  const u = useIn(delay, 22);
  return (
    <div style={{ overflow: "hidden", paddingBottom: 6 }}>
      <div style={{ translate: `0 ${(1 - u) * 105}%` }}>{children}</div>
    </div>
  );
};

export const Title: React.FC = () => {
  const a = useIn(0, 20);
  const c = useIn(28, 18);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg, padding: "100px 96px" }}>
      <Img src={staticFile("quicx-logo.svg")} style={{ height: 72, width: "auto", opacity: a, alignSelf: "flex-start" }} />
      <div style={{ marginTop: "auto", marginBottom: 40 }}>
        <Display size={150} style={{ maxWidth: 1700 }}>
          {["Quicx keeps the", "valuable work when", "memory is full"].map((ln, i) => (
            <MaskLine key={ln} delay={10 + i * 4}>
              {ln}
            </MaskLine>
          ))}
        </Display>
        <div style={{ opacity: c }}>
          <Body size={52} style={{ marginTop: 40, maxWidth: 1500 }}>
            A task queue that needs {D.rover.quicx.mem_mb.toFixed(0)} MB. Tested on three robots against RabbitMQ.
          </Body>
        </div>
      </div>
    </AbsoluteFill>
  );
};

// the problem, as arithmetic: frames in, frames analysed, a queue that fills
export const Problem: React.FC = () => {
  const frame = useCurrentFrame();
  const inHz = D.rover.cam_hz as number;
  const outHz = 1000 / (D.rover.model_ms as number);
  const cap = D.rover.capacity as number;
  const fillS = cap / (inHz - outHz);
  const t0 = 24;
  const fillFrames = Math.round(fillS * 30);
  const filled = Math.floor(
    interpolate(frame, [t0, t0 + fillFrames], [0, cap], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }),
  );
  const a = useIn(0, 18);
  const b = useIn(t0 + fillFrames + 8, 20);
  const levels = React.useMemo(() => {
    let s = 7;
    return Array.from({ length: cap }, () => {
      s = (s * 1664525 + 1013904223) % 4294967296;
      const u = s / 4294967296;
      return u < 0.62 ? 2 + Math.floor(u * 4) : u < 0.86 ? 5 + Math.floor(u * 3) : 10 + Math.floor(u * 3);
    });
  }, [cap]);
  const cols = 21;
  const pitch = 40;
  const gx = (1920 - cols * pitch) / 2;
  const gy = 470;
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      <div style={{ position: "absolute", left: 96, top: 92, opacity: a }}>
        <Display size={110}>Too many photos</Display>
      </div>
      <div style={{ position: "absolute", left: 96, top: 470, width: 300, opacity: a }}>
        <div style={{ fontFamily: F.mono, fontWeight: 560, fontSize: 96, color: C.text }}>{inHz}</div>
        <Body size={40}>photos a second come in</Body>
      </div>
      <div style={{ position: "absolute", right: 96, top: 470, width: 300, opacity: a, textAlign: "right" }}>
        <div style={{ fontFamily: F.mono, fontWeight: 560, fontSize: 96, color: C.orange }}>{outHz}</div>
        <Body size={40}>a second can be checked</Body>
      </div>
      {Array.from({ length: 7 * cols }, (_, i) => {
        const on = i < filled;
        const appear = on ? interpolate(frame, [t0 + (i / cap) * fillFrames, t0 + (i / cap) * fillFrames + 6], [0, 1], {
          extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease,
        }) : 0;
        return (
          <div
            key={i}
            style={{
              position: "absolute",
              left: gx + (i % cols) * pitch,
              top: gy + Math.floor(i / cols) * pitch,
              width: 32,
              height: 32,
              borderRadius: 4,
              border: on ? undefined : `1px solid ${C.bg3}`,
              background: on ? levelColor(levels[i]) : undefined,
              opacity: on ? appear : 1,
            }}
          />
        );
      })}
      <Label size={28} style={{ position: "absolute", left: gx, top: gy - 48, opacity: a }}>
        The queue: room for {cap} photos
      </Label>
      <div style={{ position: "absolute", left: gx, top: gy + 7 * pitch + 28, opacity: a }}>
        <span style={{ fontFamily: F.mono, fontSize: 36, color: C.text }}>{Math.min(filled, cap)}/{cap}</span>
      </div>
      <div style={{ position: "absolute", left: 96, bottom: 100, opacity: b, maxWidth: 1600 }}>
        <Body style={{ color: C.text }}>
          Full in {fillS.toFixed(0)} seconds. Now, for every new photo, one must be thrown away.
        </Body>
      </div>
    </AbsoluteFill>
  );
};
