import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { FONT_STACK, SubtitleCue } from "../types";

interface SubtitleBarProps {
  cues: SubtitleCue[];
  highlights?: string[];
  accentColor?: string;
  compact?: boolean;
}

function renderHighlightedText(text: string, highlights: string[], accentColor: string) {
  if (!highlights || highlights.length === 0) {
    return text;
  }
  const escaped = highlights
    .filter((h) => h.trim().length > 0)
    .map((h) => h.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (escaped.length === 0) return text;

  const regex = new RegExp(`(${escaped.join("|")})`, "gi");
  const parts = text.split(regex);
  return parts.map((part, idx) => {
    const isHit = highlights.some((h) => h.toLowerCase() === part.toLowerCase());
    if (!isHit) return <React.Fragment key={idx}>{part}</React.Fragment>;
    return (
      <span
        key={idx}
        style={{
          backgroundColor: accentColor,
          color: "#090d16",
          padding: "2px 10px",
          borderRadius: 8,
          margin: "0 3px",
          fontWeight: 900,
        }}
      >
        {part}
      </span>
    );
  });
}

export const SubtitleBar: React.FC<SubtitleBarProps> = ({
  cues,
  highlights = [],
  accentColor = "#fbbf24",
  compact = false,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const activeCue =
    cues.find((c) => frame >= c.startFrame && frame <= c.endFrame) ||
    cues.filter((c) => frame >= c.startFrame).slice(-1)[0];

  if (!activeCue) return null;

  const localFrame = Math.max(0, frame - activeCue.startFrame);
  const pop = spring({
    frame: localFrame,
    fps,
    config: { damping: 18, stiffness: 220, mass: 0.6 },
  });
  const translateY = interpolate(pop, [0, 1], [14, 0]);
  const opacity = interpolate(localFrame, [0, 5], [0, 1], { extrapolateRight: "clamp" });

  return (
    <div
      style={{
        fontFamily: FONT_STACK,
        opacity,
        transform: `translateY(${translateY}px)`,
        backgroundColor: "rgba(7, 10, 18, 0.78)",
        border: "1px solid rgba(255, 255, 255, 0.14)",
        backdropFilter: "blur(14px)",
        borderRadius: 20,
        padding: compact ? "18px 26px" : "22px 30px",
        boxShadow: "0 14px 40px rgba(0, 0, 0, 0.45)",
        textAlign: "center",
      }}
    >
      <div
        style={{
          fontSize: compact ? 38 : 42,
          fontWeight: 800,
          lineHeight: 1.38,
          color: "#f8fafc",
          letterSpacing: "0.01em",
        }}
      >
        {renderHighlightedText(activeCue.text, highlights, accentColor)}
      </div>
    </div>
  );
};
