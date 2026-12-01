import React from "react";
import { AbsoluteFill, Audio, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { CATEGORY_THEME, FONT_STACK, SubtitleCue, WatchlistEvent } from "../types";
import { SubtitleBar } from "./SubtitleBar";

interface OutroSceneProps {
  audio: string;
  watchlist: WatchlistEvent[];
  cta: string;
  cues: SubtitleCue[];
}

export const OutroScene: React.FC<OutroSceneProps> = ({ audio, watchlist, cta, cues }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  return (
    <AbsoluteFill
      style={{
        background: "radial-gradient(circle at 25% 20%, #312e81 0%, #0b101b 48%, #05070d 100%)",
        fontFamily: FONT_STACK,
        color: "#f8fafc",
        padding: "70px 58px 54px",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
      }}
    >
      <Audio src={staticFile(audio)} />

      <div>
        <div
          style={{
            display: "inline-block",
            padding: "10px 22px",
            borderRadius: 999,
            backgroundColor: "rgba(251, 191, 36, 0.16)",
            border: "1px solid rgba(251, 191, 36, 0.48)",
            color: "#fcd34d",
            fontSize: 24,
            fontWeight: 800,
            letterSpacing: "0.06em",
          }}
        >
          NEXT WEEK WATCHLIST · 下周风向标
        </div>
        <h2 style={{ marginTop: 24, marginBottom: 34, fontSize: 58, fontWeight: 900, lineHeight: 1.15 }}>
          下周重点盯这几件事
        </h2>

        <div style={{ display: "flex", flexDirection: "column", gap: 22 }}>
          {watchlist.map((ev, idx) => {
            const pop = spring({
              frame: Math.max(0, frame - 8 - idx * 7),
              fps,
              config: { damping: 16, stiffness: 150 },
            });
            const theme = CATEGORY_THEME[ev.category] || CATEGORY_THEME.us_stock;
            return (
              <div
                key={idx}
                style={{
                  opacity: pop,
                  transform: `translateX(${interpolate(pop, [0, 1], [-30, 0])}px)`,
                  backgroundColor: "rgba(15, 23, 42, 0.78)",
                  border: `1px solid ${theme.border}`,
                  borderLeft: `8px solid ${theme.accent}`,
                  borderRadius: 20,
                  padding: "26px 30px",
                  display: "flex",
                  alignItems: "center",
                  gap: 24,
                }}
              >
                <div
                  style={{
                    minWidth: 118,
                    fontSize: 26,
                    fontWeight: 800,
                    color: theme.accent,
                  }}
                >
                  {ev.day}
                </div>
                <div style={{ fontSize: 32, fontWeight: 700, color: "#f8fafc", lineHeight: 1.3 }}>
                  {ev.title}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
        <SubtitleBar cues={cues} accentColor="#fbbf24" compact />
        <div
          style={{
            textAlign: "center",
            fontSize: 26,
            fontWeight: 700,
            color: "#94a3b8",
            letterSpacing: "0.04em",
          }}
        >
          {cta}
        </div>
      </div>
    </AbsoluteFill>
  );
};
