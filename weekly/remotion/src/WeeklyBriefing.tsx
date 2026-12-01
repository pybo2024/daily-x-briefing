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

  // Pick up to 3 representative photos across categories (US stock, AI, Crypto) for the outro visual gallery
  const outroGallery: { image: string; label: string; category: typeof props.items[number]["category"]; objectPosition?: string }[] = [];
  const seenCats = new Set<string>();
  for (const it of props.items) {
    const firstShotWithImg = (it.shots || []).find((s) => Boolean(s.image));
    if (!firstShotWithImg || !firstShotWithImg.image) continue;
    if (!seenCats.has(it.category)) {
      seenCats.add(it.category);
      outroGallery.push({
        image: firstShotWithImg.image,
        label: firstShotWithImg.caption_badge || it.title,
        category: it.category,
        objectPosition: firstShotWithImg.object_position,
      });
    }
    if (outroGallery.length >= 3) break;
  }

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
          gallery={outroGallery}
        />
      </Sequence>
    </AbsoluteFill>
  );
};
