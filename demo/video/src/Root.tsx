import React from "react";
import { Audio } from "@remotion/media";
import { AbsoluteFill, Composition, Folder, staticFile } from "remotion";
import { fontsReady } from "./brand";
import { Ambient, Finish } from "./parts/finish";
import { TL } from "./data";
import { FullRun } from "./scenes/FullRun";
import { Inside, InsideMuJoCo } from "./scenes/Inside";
import { Open, Problem, Title } from "./scenes/Intro";
import { Drone, Line, Rover } from "./scenes/Machines";
import { Close, Memory } from "./scenes/Outro";
import { Pages, Pool } from "./scenes/Pool";
import { Rules } from "./scenes/Rules";
import { Summary } from "./scenes/Summary";
import { Teaser, TEASER_SECONDS } from "./scenes/Teaser";
import { MUJOCO_SECONDS, QuicxInTheField, TOTAL_SECONDS } from "./Video";

void fontsReady;

const FPS = 30;
const sec = (id: string) => (TL.main as { id: string; s: number }[]).find((s) => s.id === id)!.s;

const TeaserVideo: React.FC = () => (
  <AbsoluteFill>
    <Teaser />
    <Ambient />
    <Finish />
    <Audio src={staticFile("audio/teaser.wav")} />
  </AbsoluteFill>
);

const MuJoCoVideo: React.FC = () => (
  <AbsoluteFill>
    <InsideMuJoCo />
    <Ambient />
    <Finish />
    <Audio src={staticFile("audio/mujoco.wav")} />
  </AbsoluteFill>
);

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition id="QuicxInTheField" component={QuicxInTheField} durationInFrames={Math.round(TOTAL_SECONDS * FPS)}
        fps={FPS} width={1920} height={1080} />
      <Composition id="QuicxIn30Seconds" component={TeaserVideo} durationInFrames={TEASER_SECONDS * FPS}
        fps={FPS} width={1920} height={1080} />
      <Composition id="InsideMuJoCo" component={MuJoCoVideo} durationInFrames={Math.round(MUJOCO_SECONDS * FPS)}
        fps={FPS} width={1920} height={1080} />
      <Folder name="FullRuns">
        <Composition id="FullRover" component={FullRun} defaultProps={{ act: "rover" }}
          durationInFrames={TL.full.rover * FPS} fps={FPS} width={1920} height={1080} />
        <Composition id="FullLine" component={FullRun} defaultProps={{ act: "line" }}
          durationInFrames={TL.full.line * FPS} fps={FPS} width={1920} height={1080} />
        <Composition id="FullDrone" component={FullRun} defaultProps={{ act: "drone" }}
          durationInFrames={TL.full.drone * FPS} fps={FPS} width={1920} height={1080} />
        <Composition id="FullBurst" component={FullRun} defaultProps={{ act: "burst" }}
          durationInFrames={TL.full.burst * FPS} fps={FPS} width={1920} height={1080} />
      </Folder>
      <Folder name="Scenes">
        <Composition id="Open" component={Open} durationInFrames={Math.round(sec("open") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Title" component={Title} durationInFrames={Math.round(sec("title") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Problem" component={Problem} durationInFrames={Math.round(sec("problem") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Rules" component={Rules} durationInFrames={Math.round(sec("rules") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Rover" component={Rover} durationInFrames={Math.round(sec("rover") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Line" component={Line} durationInFrames={Math.round(sec("line") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Drone" component={Drone} durationInFrames={Math.round(sec("drone") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Inside" component={Inside} durationInFrames={Math.round(sec("inside") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Pool" component={Pool} durationInFrames={Math.round(sec("pool") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Pages" component={Pages} durationInFrames={Math.round(sec("pages") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Memory" component={Memory} durationInFrames={Math.round(sec("memory") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Summary" component={Summary} durationInFrames={Math.round(sec("summary") * FPS)} fps={FPS} width={1920} height={1080} />
        <Composition id="Close" component={Close} durationInFrames={Math.round(sec("close") * FPS)} fps={FPS} width={1920} height={1080} />
      </Folder>
    </>
  );
};
