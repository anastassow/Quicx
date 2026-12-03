// One machine's whole run, as it happened: the film (cutting between its close
// and wide shot every 20 s), the dashboard recorded during the same seconds in
// a corner, live counters, and the run's sound. Rendered with that run's own
// public folder (prepare.py links public-full/<act>/).
import React from "react";
import { Audio, Video } from "@remotion/media";
import { AbsoluteFill, Series, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { C, F } from "../brand";
import { D, TL } from "../data";
import { Caption, useIn } from "../parts/motion";
import { Ambient, Finish } from "../parts/finish";
import { Hud, linkAt } from "../parts/reactive";
import { counters } from "./Machines";

const WORDS: Record<string, [string, string]> = {
  rover: ["Field rover: the full run", "Cameras look for sick plants. Orange pins: sick plants Quicx found."],
  line: ["Factory line: the full run", "The near arm trusts Quicx, the far arm RabbitMQ. Same parts."],
  drone: ["Solar farm drone: the full run", "It looks for hot panels. Past the ring there is no radio."],
  burst: ["Memory test: the full run", "200,000 tasks at once, then done. Watch the memory."],
};

const Clock: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = frame / fps;
  return (
    <div style={{ position: "absolute", left: 96, top: 72, fontFamily: F.mono, fontWeight: 560, fontSize: 40, color: C.text,
      background: "rgba(6, 16, 21, 0.86)", border: `1px solid ${C.lineStrong}`, borderRadius: 4, padding: "8px 18px" }}>
      {String(Math.floor(s / 60)).padStart(2, "0")}:{String(Math.floor(s % 60)).padStart(2, "0")}
    </div>
  );
};

const LiveHud: React.FC<{ act: string }> = ({ act }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  if (act === "drone") {
    const l = linkAt(D.events.drone.outages, frame / fps);
    return (
      <Hud runStart={0} counters={counters("drone")} corner="bl" appear={5 * fps + 6}
        status={{ label: l.on ? "radio link up" : "radio link down", on: l.on, since: l.since }} />
    );
  }
  return <Hud runStart={0} counters={counters(act)} corner="bl" appear={5 * fps + 6} />;
};

export const FullRun: React.FC<{ act: string }> = ({ act }) => {
  const { fps, durationInFrames } = useVideoConfig();
  const sw = TL.full.switch * fps;
  const pip = useIn(4 * fps, 14);
  const [title, line] = WORDS[act];
  const shots: { from: number; len: number; src: string }[] = [];
  if (act !== "burst") {
    for (let f = 0, k = 0; f < durationInFrames; f += sw, k++) {
      shots.push({ from: f, len: Math.min(sw, durationInFrames - f), src: k % 2 === 0 ? "film-close.mp4" : "film-wide.mp4" });
    }
  }
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      {act === "burst" ? (
        <Video src={staticFile("dashboard.mp4")} muted style={{ width: 1920, height: 1080 }} />
      ) : (
        <Series>
          {shots.map((s) => (
            <Series.Sequence key={s.from} name={s.src} durationInFrames={s.len} premountFor={fps}>
              <Video src={staticFile(s.src)} trimBefore={s.from} muted style={{ width: 1920, height: 1080 }} />
            </Series.Sequence>
          ))}
        </Series>
      )}
      {act !== "burst" ? (
        <>
          <div style={{ position: "absolute", right: 96, top: 72, width: 640, height: 360, borderRadius: 4, overflow: "hidden",
            border: `1px solid ${C.lineStrong}`, opacity: pip, boxShadow: "0 12px 32px rgba(0, 0, 0, 0.45)" }}>
            <Video src={staticFile("dashboard.mp4")} muted style={{ width: 640, height: 360 }} />
          </div>
          <Clock />
          <LiveHud act={act} />
        </>
      ) : null}
      <Series>
        <Series.Sequence name="Title" durationInFrames={5 * fps} premountFor={fps}>
          <Caption title={title} line={line} start={4} />
        </Series.Sequence>
      </Series>
      <Ambient />
      <Finish />
      <Audio src={staticFile("score.wav")} />
    </AbsoluteFill>
  );
};
