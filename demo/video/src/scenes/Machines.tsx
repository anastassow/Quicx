import React from "react";
import { AbsoluteFill, Series, useCurrentFrame, useVideoConfig } from "remotion";
import { C } from "../brand";
import { D, TL } from "../data";
import { Compare } from "../parts/compare";
import { Caption, Clip, Tag } from "../parts/motion";
import { Counter, Hud, linkAt, PushIn } from "../parts/reactive";

const parts = (id: string) => TL.main.find((s: { id: string }) => s.id === id).parts as [string, number, string?][];

// what each machine's footage counts, from the run's own events
export const counters = (act: string): Counter[] => {
  const e = D.events[act];
  if (act === "rover")
    return [
      { label: "Quicx: sick patches found", color: C.orange, times: e.quicx, accent: true },
      { label: "RabbitMQ: sick patches found", color: C.other, times: e.other, accent: true },
    ];
  if (act === "line")
    return [
      { label: "Quicx arm: rusty parts removed", color: C.orange, times: e.quicx, accent: true },
      { label: "RabbitMQ arm: rusty parts shipped", color: C.red, times: e.shipped_other },
    ];
  return [
    { label: "Quicx: hot panels found", color: C.orange, times: e.quicx.map((x: [number, boolean]) => x[0]), accent: true },
    { label: "RabbitMQ: hot panels found", color: C.other, times: e.other.map((x: [number, boolean]) => x[0]), accent: true },
  ];
};

// the radio's state at each frame, for the drone's counters
const LinkHud: React.FC<{ start: number; appear: number }> = ({ start, appear }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const l = linkAt(D.events.drone.outages, start + frame / fps);
  return (
    <Hud
      runStart={start}
      counters={counters("drone")}
      appear={appear}
      status={{ label: l.on ? "radio on" : "no radio", on: l.on, since: l.since }}
    />
  );
};

// a film shot of the run, with what happened in it counted on the frame it happened
export const Film: React.FC<{ act: string; clip: string; title?: string; line?: string; tag?: string }> = ({
  act,
  clip,
  title,
  line,
  tag,
}) => {
  const start = D.clips[clip].start as number;
  const appear = title ? 14 : 4;
  return (
    <AbsoluteFill>
      <PushIn>
        <Clip src={`clips/${clip}.mp4`} />
      </PushIn>
      {title && line ? <Caption title={title} line={line} /> : null}
      {tag ? <Tag>{tag}</Tag> : null}
      {act === "drone" ? (
        <LinkHud start={start} appear={appear} />
      ) : (
        <Hud runStart={start} counters={counters(act)} appear={appear} />
      )}
    </AbsoluteFill>
  );
};

// what each film shot says: a name and one short sentence, or a small tag
const SHOTS: Record<string, { title?: string; line?: string; tag?: string }> = {
  "rover-film": { title: "Field rover", line: "Its cameras look for sick plants. Every photo goes to Quicx and to RabbitMQ." },
  "line-wide": { title: "Factory line", line: "Two robot arms, the same parts. One arm trusts Quicx, the other RabbitMQ." },
  "line-close": { tag: "Rust found in time: the arm pushes the part out" },
  "drone-wide": { title: "Solar farm drone", line: "It looks for hot solar panels. Past the ring it has no radio." },
  "drone-close": { tag: "Orange pins: hot panels Quicx found" },
};

// a machine: its film shots, then what they prove, in numbers from the run
const Machine: React.FC<{ act: string; result: React.ReactNode }> = ({ act, result }) => {
  const { fps } = useVideoConfig();
  return (
    <Series>
      {parts(act).map(([kind, secs, clip]) => (
        <Series.Sequence key={`${kind}-${clip ?? "r"}`} name={clip ?? "result"} durationInFrames={Math.round(secs * fps)} premountFor={fps}>
          {kind === "film" ? <Film act={act} clip={clip!} {...SHOTS[clip!]} /> : result}
        </Series.Sequence>
      ))}
    </Series>
  );
};

const foot = (act: { seconds: number }) => `One ${Math.floor(act.seconds)} s run · same photos for both queues · RabbitMQ ${D.rabbit_version}, default overflow (drop-head)`;

export const Rover: React.FC = () => {
  const r = D.rover;
  return (
    <Machine act="rover" result={
      <Compare
        title="Quicx keeps the photos of sick plants"
        line={r.stop.quicx_ms !== null && r.stop.other_ms === null
          ? `An emergency STOP also got through Quicx in ${r.stop.quicx_ms} ms. RabbitMQ lost it.` : ""}
        otherName="RabbitMQ"
        rows={[
          { name: "Sick plant patches found", quicx: r.quicx.patches_found, other: r.other.patches_found, max: r.patches_seen, of: r.patches_seen },
          { name: "Photos of sick plants checked", quicx: r.quicx.sick_pct, other: r.other.sick_pct, max: 100, unit: "%", digits: 0 },
        ]}
        footer={foot(r)}
      />
    } />
  );
};

export const Line: React.FC = () => {
  const l = D.line;
  return (
    <Machine act="line" result={
      <Compare
        title="Lose the photo, ship the rusty part"
        line="With RabbitMQ the photos of rust were thrown away, so the arm never knew."
        otherName="RabbitMQ"
        rows={[
          { name: "Rusty parts shipped to customers", quicx: l.quicx.shipped_bad, other: l.other.shipped_bad, max: l.defective, of: l.defective },
          { name: "Photos of rust that were checked", quicx: l.quicx.flag_pct, other: l.other.flag_pct, max: 100, unit: "%", digits: 0 },
        ]}
        footer={foot(l)}
      />
    } />
  );
};

export const Drone: React.FC = () => {
  const d = D.drone;
  return (
    <Machine act="drone" result={
      <Compare
        title="Quicx holds what matters until the radio is back"
        line="Out of range nothing can be checked. The queue on the drone must keep the right photos."
        otherName="RabbitMQ"
        rows={[
          { name: "Hot panels found out of radio range", quicx: d.quicx.found_down, other: d.other.found_down, max: d.seen_beyond_range, of: d.seen_beyond_range },
          { name: "Hot panels found in total", quicx: d.quicx.found, other: d.other.found, max: d.seen, of: d.seen },
        ]}
        footer={foot(d)}
      />
    } />
  );
};
