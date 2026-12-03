import React from "react";
import { AbsoluteFill, Easing, interpolate, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { Video } from "@remotion/media";
import { C, EASE_OUT, F } from "../brand";
import { Body, Display, Label } from "./type";

export const ease = Easing.bezier(...EASE_OUT);

// 0 -> 1 over [start, start + dur] frames, exponential ease-out
export const useIn = (start: number, dur = 18) => {
  const frame = useCurrentFrame();
  return interpolate(frame, [start, start + dur], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: ease,
  });
};

// a number that counts up to its measured value, then holds
export const CountUp: React.FC<{
  value: number;
  start: number;
  dur?: number;
  digits?: number;
  suffix?: string;
  style?: React.CSSProperties;
}> = ({ value, start, dur = 30, digits = 0, suffix = "", style }) => {
  const u = useIn(start, dur);
  const v = value * u;
  return (
    <span style={{ fontFamily: F.mono, fontVariantNumeric: "tabular-nums", ...style }}>
      {v.toFixed(digits)}
      {suffix}
    </span>
  );
};

// a recorded clip, optionally cropped to a region of its 1920 x 1080 frame
export const Clip: React.FC<{
  src: string;
  trimBefore?: number; // s into the file
  crop?: [number, number, number, number]; // x, y, w, h in source pixels, at the end of the move
  cropFrom?: [number, number, number, number];
  moveAt?: [number, number]; // frames: the crop moves from cropFrom to crop between these
}> = ({ src, trimBefore = 0, crop, cropFrom, moveAt }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const full: [number, number, number, number] = [0, 0, 1920, 1080];
  const a = cropFrom ?? crop ?? full;
  const b = crop ?? full;
  const u = moveAt
    ? interpolate(frame, moveAt, [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease })
    : 1;
  const r = a.map((v, i) => v + (b[i] - v) * u);
  const k = 1920 / r[2];
  return (
    <AbsoluteFill style={{ overflow: "hidden", backgroundColor: C.bg }}>
      <Video
        src={staticFile(src)}
        trimBefore={Math.round(trimBefore * fps)}
        muted
        style={{
          position: "absolute",
          width: 1920,
          height: 1080,
          left: 0,
          top: 0,
          transformOrigin: "0 0",
          scale: `${k}`,
          translate: `${-r[0] * k}px ${-r[1] * k}px`,
        }}
      />
    </AbsoluteFill>
  );
};

// words that rise into place one after another, each out of its own mask
export const Words: React.FC<{ text: string; start: number; step?: number }> = ({ text, start, step = 2 }) => {
  const frame = useCurrentFrame();
  return (
    <>
      {text.split(" ").map((w, i) => {
        const u = interpolate(frame, [start + i * step, start + i * step + 14], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
          easing: ease,
        });
        return (
          <span key={i} style={{ display: "inline-block", overflow: "hidden", verticalAlign: "top", paddingBottom: "0.08em" }}>
            <span style={{ display: "inline-block", translate: `0 ${(1 - u) * 110}%` }}>{w}</span>
            {"\u00a0"}
          </span>
        );
      })}
    </>
  );
};

// the caption over footage: a name and one short sentence, bottom left, on a
// dark band so it reads over any frame; the words rise in
export const Caption: React.FC<{ title: string; line: string; start?: number }> = ({ title, line, start = 6 }) => {
  const u = useIn(start, 14);
  return (
    <AbsoluteFill style={{ justifyContent: "flex-end" }}>
      <div
        style={{
          background: `linear-gradient(to top, ${C.bg} 0%, rgba(10, 23, 29, 0.86) 58%, rgba(10, 23, 29, 0) 100%)`,
          padding: "180px 96px 92px 96px",
          opacity: u,
        }}
      >
        <Display size={104}>
          <Words text={title} start={start} />
        </Display>
        <Body size={48} style={{ marginTop: 22, maxWidth: 1500, color: C.text }}>
          <Words text={line} start={start + 8} step={1} />
        </Body>
      </div>
    </AbsoluteFill>
  );
};

// a label that names what a clip is, top left, small
export const Tag: React.FC<{ children: React.ReactNode; start?: number }> = ({ children, start = 0 }) => {
  const u = useIn(start, 14);
  return (
    <div
      style={{
        position: "absolute",
        left: 96,
        top: 72,
        opacity: u,
        padding: "12px 20px",
        background: C.well,
        border: `1px solid ${C.lineStrong}`,
        borderRadius: 4,
      }}
    >
      <Label size={28} style={{ color: C.text }}>
        {children}
      </Label>
    </div>
  );
};

// one region of a recorded clip, scaled into a box: used to put the two queue
// cards of a dashboard side by side
export const Region: React.FC<{
  src: string;
  trimBefore?: number;
  region: [number, number, number, number]; // x, y, w, h in the source
  box: [number, number, number]; // left, top, width (height follows the region)
}> = ({ src, trimBefore = 0, region, box }) => {
  const { fps } = useVideoConfig();
  const k = box[2] / region[2];
  return (
    <div
      style={{
        position: "absolute",
        left: box[0],
        top: box[1],
        width: box[2],
        height: region[3] * k,
        overflow: "hidden",
        borderRadius: 4,
        border: `1px solid ${C.lineStrong}`,
      }}
    >
      <Video
        src={staticFile(src)}
        trimBefore={Math.round(trimBefore * fps)}
        muted
        style={{
          position: "absolute",
          width: 1920,
          height: 1080,
          left: 0,
          top: 0,
          transformOrigin: "0 0",
          scale: `${k}`,
          translate: `${-region[0] * k}px ${-region[1] * k}px`,
        }}
      />
    </div>
  );
};
