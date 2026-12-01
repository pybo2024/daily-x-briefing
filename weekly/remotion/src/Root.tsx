import React from "react";
import { Composition } from "remotion";
import { WeeklyBriefing } from "./WeeklyBriefing";
import { WeeklyBriefingProps } from "./types";
import propsData from "./props.json";

const typedProps = propsData as unknown as WeeklyBriefingProps;

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="WeeklyBriefing"
      component={WeeklyBriefing}
      durationInFrames={typedProps.totalDurationInFrames || 3600}
      fps={typedProps.fps || 30}
      width={typedProps.width || 1080}
      height={typedProps.height || 1350}
      defaultProps={typedProps}
    />
  );
};
