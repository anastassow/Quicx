// How Quicx keeps memory (src/alloc/apool.h): one fixed budget cut into 16 KiB
// pages; a page holds tasks of one size; a burst fills pages; a page that
// empties goes back to the operating system. Then the real thing: the memory
// test's dashboard drawing the 64 MB budget page by page.
import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { C } from "../brand";
import { D } from "../data";
import { ease, Region, useIn } from "../parts/motion";
import { Body, Display, Label } from "../parts/type";

// the beats of the explanation, in frames (score.py puts its sounds on these)
export const POOL = { pages: 6, zoom: 96, fill: 200, drain: 290 };

const COLS = 12;
const ROWS = 6;
const SIZE = 74;
const GAP = 12;
const GX = 96;
const GY = 330;

// which order the pages fill and empty in: a wave across, with a little scatter
const order = (i: number) => (i % COLS) * 1.0 + ((i * 7) % 5) * 0.35 + Math.floor(i / COLS) * 0.5;

const Caption: React.FC<{ from: number; to: number; children: React.ReactNode }> = ({ from, to, children }) => {
  const frame = useCurrentFrame();
  const u = interpolate(frame, [from, from + 12, to - 8, to], [0, 1, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <Body size={50} style={{ position: "absolute", left: 96, top: 210, maxWidth: 1700, color: C.text, opacity: u, translate: `0 ${(1 - u) * 12}px` }}>
      {children}
    </Body>
  );
};

// one page, close up: 146 blocks of 112 bytes (16,384 / 112), all one size
const PageCloseUp: React.FC<{ start: number }> = ({ start }) => {
  const frame = useCurrentFrame();
  const a = interpolate(frame, [start, start + 16], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease });
  const per = Math.floor(16384 / 112);
  return (
    <div style={{ position: "absolute", left: 1190, top: 330, opacity: a, scale: `${0.85 + 0.15 * a}`, transformOrigin: "left top" }}>
      <div style={{ width: 13 * 40 + 24, padding: 12, border: `2px solid ${C.orange}`, borderRadius: 6, display: "flex", flexWrap: "wrap", gap: 4 }}>
        {Array.from({ length: per }, (_, k) => {
          const on = frame > start + 20 + k * 0.6;
          return <div key={k} style={{ width: 36, height: 22, borderRadius: 3, background: on ? C.orange : C.bg3 }} />;
        })}
      </div>
      <Label size={28} style={{ marginTop: 16, color: C.text }}>
        One 16 KB page = {per} tasks of 112 bytes
      </Label>
    </div>
  );
};

export const Pool: React.FC = () => {
  const frame = useCurrentFrame();
  const head = useIn(0, 14);
  const n = COLS * ROWS;
  const zoomed = frame >= POOL.zoom && frame < POOL.fill;
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      <Display size={96} style={{ position: "absolute", left: 96, top: 84, opacity: head }}>How Quicx keeps memory</Display>
      <Caption from={POOL.pages} to={POOL.zoom}>One fixed budget, cut into 16 KB pages. It never grows.</Caption>
      <Caption from={POOL.zoom} to={POOL.fill}>Each page holds tasks of one size.</Caption>
      <Caption from={POOL.fill} to={POOL.drain}>A burst arrives: pages fill up.</Caption>
      <Caption from={POOL.drain} to={9999}>
        Empty pages go back to the system, all but a small reserve. Tasks never move.
      </Caption>
      {Array.from({ length: n }, (_, i) => {
        const x = GX + (i % COLS) * (SIZE + GAP);
        const y = GY + Math.floor(i / COLS) * (SIZE + GAP);
        const appear = interpolate(frame, [POOL.pages + order(i) * 2, POOL.pages + order(i) * 2 + 12], [0, 1], {
          extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease,
        });
        // the burst fills about two thirds of the pages, then they drain
        const used = order(i) < 9.5;
        const fill = used ? interpolate(frame, [POOL.fill + order(i) * 3, POOL.fill + order(i) * 3 + 8], [0, 1], {
          extrapolateLeft: "clamp", extrapolateRight: "clamp" }) : 0;
        const drain = used ? interpolate(frame, [POOL.drain + 10 + order(i) * 3, POOL.drain + 10 + order(i) * 3 + 10], [0, 1], {
          extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease }) : 0;
        const level = fill * (1 - drain);
        const dim = zoomed && i !== 0 ? 0.25 : 1;
        return (
          <div key={i} style={{
            position: "absolute", left: x, top: y - drain * 10, width: SIZE, height: SIZE, borderRadius: 5,
            opacity: appear * dim,
            background: level > 0.01 ? `rgba(255, 87, 0, ${0.25 + 0.75 * level})` : "transparent",
            border: `2px solid ${i === 0 && zoomed ? C.orange : level > 0.5 ? C.orange : C.lineStrong}`,
          }} />
        );
      })}
      {zoomed ? <PageCloseUp start={POOL.zoom + 4} /> : null}
    </AbsoluteFill>
  );
};

// the real 64 MB budget during the memory test, page by page (its own dashboard)
const GRID: [number, number, number, number] = [1188, 330, 700, 202];

export const Pages: React.FC = () => {
  const a = useIn(8, 14);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      <Display size={84} style={{ position: "absolute", left: 96, top: 84 }}>The real budget, page by page</Display>
      <Region src="clips/pages.mp4" region={GRID} box={[96, 230, 1728]} />
      <Label size={28} style={{ position: "absolute", left: 96, top: 752 }}>
        64 MB budget · 4,096 pages of 16 KB · counts from quicx status
      </Label>
      <Body size={44} style={{ position: "absolute", left: 96, top: 812, maxWidth: 1650, color: C.text, opacity: a }}>
        Recorded during the memory test: {D.burst.tasks.toLocaleString("en-US")} tasks arrive, the pages fill, and each
        page goes dark the moment it holds no task.
      </Body>
    </AbsoluteFill>
  );
};
