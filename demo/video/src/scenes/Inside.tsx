import React from "react";
import { AbsoluteFill, Img, Series, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { C, F } from "../brand";
import { D, TL } from "../data";
import { Caption, Clip, Region, Tag, useIn } from "../parts/motion";
import { PushIn } from "../parts/reactive";
import { Body, Display, Label } from "../parts/type";

const WORDS: Record<string, [string, string]> = {
  "line-contacts": ["Real contact physics", "MuJoCo computes every touch. The arrows are the forces on the part."],
  "drone-thrust": ["Real flight", "The drone flies on four rotors. Each arrow is one rotor's push."],
  "thermal-pipeline": ["How the heat camera works", ""],
  "panda-joints": ["Franka Emika Panda", "The model of a real robot arm. Seven joints; the arrows are their axes."],
  "x2-anatomy": ["Skydio X2", "The model of a real drone. Each arrow is one rotor holding it up."],
};

// the four panels of the thermal pipeline, and what each one is
const PANELS: [string, string][] = [
  ["Normal camera", "what you would see"],
  ["Objects", "MuJoCo knows what each pixel shows"],
  ["Heat", "each object has a temperature"],
  ["Hot spots", "a small hot patch is a problem"],
];

const ThermalLabels: React.FC<{ at: number }> = ({ at }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const th = D.thermal;
  const i = Math.min(th.hot_px.length - 1, Math.round(at * fps) + frame);
  const n = th.hot_px[i] as number;
  const verdict = n >= th.hot_min && n <= th.hot_max ? "a hot spot" : n > 0 ? "warm, not a hot spot" : "nothing hot";
  return (
    <>
      {PANELS.map(([title, sub], k) => {
        // beside each 560 x 420 panel (xray.py puts them at these places)
        const x = [96, 980][k % 2] + 560 + 28;
        const y = [150, 610][Math.floor(k / 2)] + 8;
        return (
          <div key={title} style={{ position: "absolute", left: x, top: y, width: 280 }}>
            <div style={{ display: "flex", alignItems: "baseline", gap: 14 }}>
              <span style={{ fontFamily: F.mono, fontWeight: 560, fontSize: 34, color: C.orange }}>{k + 1}</span>
              <Display size={40}>{title}</Display>
            </div>
            <Body size={28} style={{ marginTop: 10, color: C.body }}>{sub}</Body>
            {k === 3 ? (
              <div style={{ marginTop: 22 }}>
                <span style={{ fontFamily: F.mono, fontWeight: 560, fontSize: 48, color: n ? C.orange : C.muted }}>{n}</span>
                <span style={{ fontFamily: F.mono, fontSize: 28, color: C.body }}> hot pixels</span>
                <Body size={28} style={{ color: n >= th.hot_min ? C.text : C.muted }}>{verdict}</Body>
              </div>
            ) : null}
          </div>
        );
      })}
    </>
  );
};

// one of MuJoCo's own views, with its words
export const Xray: React.FC<{ name: string; at: number; caption?: boolean }> = ({ name, at, caption = true }) => {
  const [title, line] = WORDS[name];
  if (name === "thermal-pipeline") {
    return (
      <AbsoluteFill style={{ backgroundColor: C.bg }}>
        <Clip src={`mujoco/${name}.mp4`} trimBefore={at} />
        <ThermalLabels at={at} />
        <Tag>{title}</Tag>
      </AbsoluteFill>
    );
  }
  return (
    <AbsoluteFill>
      <PushIn amount={0.04}>
        <Clip src={`mujoco/${name}.mp4`} trimBefore={at} />
      </PushIn>
      {caption ? <Caption title={title} line={line} start={6} /> : <Tag>{title}</Tag>}
    </AbsoluteFill>
  );
};

// the main video's look inside: three of MuJoCo's views, five seconds each
export const Inside: React.FC = () => {
  const { fps } = useVideoConfig();
  return (
    <Series>
      {(TL.inside as [string, number, number][]).map(([name, s, at]) => (
        <Series.Sequence key={name} name={name} durationInFrames={Math.round(s * fps)} premountFor={fps}>
          <Xray name={name} at={at} caption={false} />
        </Series.Sequence>
      ))}
    </Series>
  );
};

// ---------------------------------------------------------------- the MuJoCo video
const MjIntro: React.FC = () => {
  const a = useIn(0, 20);
  const b = useIn(14, 20);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg, padding: "100px 96px" }}>
      <Img src={staticFile("quicx-logo.svg")} style={{ height: 64, width: "auto", alignSelf: "flex-start", opacity: a }} />
      <div style={{ marginTop: "auto", marginBottom: 30, opacity: b }}>
        <Display size={140}>Inside the simulations</Display>
        <Body size={52} style={{ marginTop: 32, maxWidth: 1450 }}>
          The robots run in MuJoCo, a free physics engine from Google DeepMind. Here is what it computes.
        </Body>
      </div>
    </AbsoluteFill>
  );
};

const Replay: React.FC = () => {
  const a = useIn(6, 18);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      <Display size={72} style={{ position: "absolute", left: 96, top: 80 }}>The same run, twice</Display>
      <Region src="clips/replay-film.mp4" region={[0, 0, 1920, 1080]} box={[96, 220, 848]} />
      <Region src="clips/replay-dash.mp4" region={[0, 0, 1920, 1080]} box={[976, 220, 848]} />
      <Label size={28} style={{ position: "absolute", left: 96, top: 714 }}>Film</Label>
      <Label size={28} style={{ position: "absolute", left: 976, top: 714 }}>Dashboard, recorded live</Label>
      <Body style={{ position: "absolute", left: 96, top: 800, maxWidth: 1600, color: C.text, opacity: a }}>
        The film replays the run's saved state. So the film and the dashboard show the same seconds.
      </Body>
    </AbsoluteFill>
  );
};

const MjOutro: React.FC = () => {
  const a = useIn(0, 20);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg, padding: "100px 96px", opacity: a }}>
      <Display size={96}>Run it yourself</Display>
      <div style={{ marginTop: 50, fontFamily: F.mono, fontSize: 36, lineHeight: 1.7, color: C.text }}>
        <div>python3 demo/mujoco/line.py --quicx ./quicxd</div>
        <div>python3 demo/mujoco/drone.py --quicx ./quicxd</div>
        <div>python3 demo/mujoco/xray.py</div>
      </div>
      <Body size={36} style={{ marginTop: "auto", color: C.body, maxWidth: 1600 }}>
        mujoco.org · github.com/google-deepmind/mujoco_menagerie (Apache-2.0) · quicx.dev
      </Body>
    </AbsoluteFill>
  );
};

export const InsideMuJoCo: React.FC = () => {
  const { fps } = useVideoConfig();
  return (
    <Series>
      {(TL.mujoco as { id: string; s: number; clip?: string; at?: number }[]).map((sc) => (
        <Series.Sequence key={sc.id} name={sc.id} durationInFrames={Math.round(sc.s * fps)} premountFor={fps}>
          {sc.id === "intro" ? <MjIntro /> : sc.id === "replay" ? <Replay /> : sc.id === "outro" ? <MjOutro /> : (
            <Xray name={sc.clip!} at={sc.at ?? 0} />
          )}
        </Series.Sequence>
      ))}
    </Series>
  );
};
