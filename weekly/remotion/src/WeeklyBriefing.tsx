import React from "react";
import { AbsoluteFill, Audio, Sequence, staticFile } from "remotion";
import { WeeklyBriefingProps } from "./types";
import { IntroScene } from "./components/IntroScene";
import { NewsScene } from "./components/NewsScene";
import { OutroScene } from "./components/OutroScene";

export const WeeklyBriefing: React.FC<WeeklyBriefingProps> = (props) => {
  let cursor = 0;
  const introStart = cursor;
  cursor += props.intro.durationInFrames;

  const itemSchedules = props.items.map((item) => {
    const start = cursor;
    cursor += item.durationInFrames;
    return { item, start };
  });

  const outroStart = cursor;

  return (
    <AbsoluteFill style={{ backgroundColor: "#05070d" }}>
      {/* Subtle ducked ambient BGM spanning the full video */}
      {props.bgmAudio ? <Audio src={staticFile(props.bgmAudio)} volume={0.14} /> : null}

      <Sequence from={introStart} durationInFrames={props.intro.durationInFrames}>
        <IntroScene
          weekLabel={props.weekLabel}
          dateRange={props.dateRange}
          title={props.title}
          subtitle={props.subtitle}
          audio={props.intro.audio}
          marketSnapshot={props.intro.marketSnapshot}
          cues={props.intro.cues}
        />
      </Sequence>

      {itemSchedules.map(({ item, start }, idx) => (
        <Sequence key={item.id} from={start} durationInFrames={item.durationInFrames}>
          <NewsScene
            item={item}
            index={idx}
            totalItems={props.items.length}
            weekLabel={props.weekLabel}
          />
        </Sequence>
      ))}

      <Sequence from={outroStart} durationInFrames={props.outro.durationInFrames}>
        <OutroScene
          audio={props.outro.audio}
          watchlist={props.outro.watchlist}
          cta={props.outro.cta}
          cues={props.outro.cues}
        />
      </Sequence>
    </AbsoluteFill>
  );
};
