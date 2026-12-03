import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { C, F, levelColor } from "../brand";
import { TL } from "../data";
import { ease, useIn } from "../parts/motion";
import { Mark } from "../parts/reactive";
import { ARRIVALS, dropHeadStep, Item, play, quicxStep, Step } from "../parts/queue";
import { Body, Display, Label } from "../parts/type";

const COLS = 21;
const CELL = 30;
const PITCH = 36;
const GRID_Y = 452;
const TRAY_Y = GRID_Y + 7 * PITCH + 70;

// when each frame arrives: two slowly, then the rest at a steady pace (score.py
// puts a sound on each of these frames)
const RE = TL.rules_events;
export const EVENTS = ARRIVALS.map((_, k) => (k < 2 ? RE.first + k * RE.gap_first : RE.rest + (k - 2) * RE.gap));
const dur = (k: number) => (k < 2 ? 26 : 12);

const QUICX = play(quicxStep);
const RABBIT = play(dropHeadStep);

type XY = [number, number];
const slot = (gx: number, i: number): XY => [gx + (i % COLS) * PITCH, GRID_Y + Math.floor(i / COLS) * PITCH];
const traySlot = (gx: number, j: number): XY => [gx + j * PITCH, TRAY_Y];

const Cell: React.FC<{ xy: XY; level: number; lost?: boolean; opacity?: number }> = ({ xy, level, lost, opacity = 1 }) => (
  <div
    style={{
      position: "absolute",
      left: xy[0],
      top: xy[1],
      width: CELL,
      height: CELL,
      borderRadius: 4,
      background: levelColor(level),
      boxShadow: lost ? `0 0 0 3px ${C.red}` : undefined,
      opacity,
    }}
  />
);

const Grid: React.FC<{ steps: Step[]; gx: number }> = ({ steps, gx }) => {
  const frame = useCurrentFrame();
  let k = 0;
  while (k < EVENTS.length && EVENTS[k] <= frame) k++;
  const now = steps[k];
  const prev = steps[Math.max(0, k - 1)];
  const u = k === 0 ? 1 : interpolate(frame, [EVENTS[k - 1], EVENTS[k - 1] + dur(k - 1)], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: ease,
  });
  const lerp = (a: XY, b: XY): XY => [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u];
  const entry: XY = [gx - 96, GRID_Y + 3 * PITCH];
  const prevIndex = new Map(prev.queue.map((it, i) => [it.id, i]));
  const cells: React.ReactNode[] = [];

  // empty slots
  for (let i = 0; i < 7 * COLS; i++) {
    const [x, y] = slot(gx, i);
    cells.push(
      <div key={`s${i}`} style={{ position: "absolute", left: x, top: y, width: CELL, height: CELL, borderRadius: 4, border: `1px solid ${C.bg3}` }} />,
    );
  }
  now.queue.forEach((it: Item, i) => {
    const from = prevIndex.has(it.id) ? slot(gx, prevIndex.get(it.id)!) : entry;
    cells.push(<Cell key={it.id} xy={k === 0 ? slot(gx, i) : lerp(from, slot(gx, i))} level={it.level} />);
  });
  // what was thrown away so far, oldest left; the newest one travels there now
  const lost = steps.slice(1, k + 1).map((s) => s.lost!);
  lost.forEach((it, j) => {
    const target = traySlot(gx, j);
    let xy = target;
    if (j === lost.length - 1 && k > 0) {
      const from = prevIndex.has(it.id) ? slot(gx, prevIndex.get(it.id)!) : entry;
      xy = lerp(from, target);
    }
    cells.push(<Cell key={`l${it.id}`} xy={xy} level={it.level} lost />);
  });
  return <>{cells}</>;
};

const Side: React.FC<{ gx: number; name: string; rule: string; what: React.ReactNode; accent: string; steps: Step[] }> = ({
  gx,
  name,
  rule,
  what,
  accent,
  steps,
}) => {
  const a = useIn(10, 18);
  const b = useIn(EVENTS[0] + 20, 20);
  return (
    <>
      <div style={{ position: "absolute", left: gx, top: 330, opacity: a }}>
        <div style={{ display: "flex", alignItems: "baseline", gap: 22 }}>
          <div style={{ width: 22, height: 22, borderRadius: 3, background: accent, alignSelf: "center" }} />
          <Display size={64}>{name}</Display>
          <span style={{ fontFamily: F.mono, fontSize: 30, color: accent === C.orange ? C.orange : C.body }}>{rule}</span>
        </div>
      </div>
      <div style={{ opacity: a }}>
        <Grid steps={steps} gx={gx} />
      </div>
      <Label size={26} style={{ position: "absolute", left: gx, top: TRAY_Y - 44, opacity: a }}>
        Thrown away
      </Label>
      <Body size={46} style={{ position: "absolute", left: gx, top: TRAY_Y + 70, width: 760, opacity: b, color: C.text }}>
        {what}
      </Body>
    </>
  );
};

export const Rules: React.FC = () => {
  const head = useIn(0, 18);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      <div style={{ position: "absolute", left: 96, top: 92, opacity: head }}>
        <Display size={110}>Which photo is thrown away?</Display>
        <Body size={44} style={{ marginTop: 14, maxWidth: 1300 }}>
          Brighter square, more important photo.
        </Body>
      </div>
      <Side gx={96} name="Quicx" rule="" accent={C.orange} steps={QUICX}
        what={<>Throws away the <Mark color={C.orange} start={EVENTS[0] + 30}>least</Mark> important photo.</>} />
      <Side gx={1068} name="RabbitMQ" rule="default setting" accent={C.other} steps={RABBIT}
        what={<>Throws away the <Mark color={C.red} start={EVENTS[0] + 34}>most</Mark> important photo.</>} />
    </AbsoluteFill>
  );
};
