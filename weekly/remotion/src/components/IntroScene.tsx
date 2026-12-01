import React from "react";
import { AbsoluteFill, Audio, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { CATEGORY_THEME, FONT_STACK, MarketItem, SubtitleCue } from "../types";
import { SubtitleBar } from "./SubtitleBar";

interface IntroSceneProps {
  weekLabel: string;
  dateRange: string;
  title: string;
  subtitle: string;
  audio: string;
  marketSnapshot: MarketItem[];
  cues: SubtitleCue[];
}

const SparklineSvg: React.FC<{ points: number[]; isUp: boolean; progress: number }> = ({
  points,
  isUp,
  progress,
}) => {
  if (!points || points.length < 2) return null;
  const w = 160;
  const h = 44;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const coords = points.map((v, i) => {
    const x = (i / (points.length - 1)) * w;
    const y = h - 6 - ((v - min) / span) * (h - 12);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const pathD = `M ${coords.join(" L ")}`;
  const stroke = isUp ? "#34d399" : "#f87171";

  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} fill="none">
      <path
        d={pathD}
        stroke={stroke}
        strokeWidth={3.5}
        strokeLinecap="round"
        strokeLinejoin="round"
        strokeDasharray={320}
        strokeDashoffset={320 * (1 - progress)}
      />
    </svg>
  );
};

export const IntroScene: React.FC<IntroSceneProps> = ({
  weekLabel,
  dateRange,
  title,
  subtitle,
  audio,
  marketSnapshot,
  cues,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const headerSpring = spring({ frame, fps, config: { damping: 16, stiffness: 120 } });
  const headerY = interpolate(headerSpring, [0, 1], [36, 0]);
  const lineProgress = interpolate(frame, [18, 65], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <AbsoluteFill
      style={{
        background:
          "radial-gradient(circle at 75% 15%, #1e3a8a 0%, #0b101b 45%, #05070d 100%)",
        fontFamily: FONT_STACK,
        color: "#f8fafc",
        padding: "64px 56px 52px",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
      }}
    >
      <Audio src={staticFile(audio)} />

      {/* Subtle architectural grid overlay */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          backgroundImage:
            "linear-gradient(rgba(148,163,184,0.06) 1px, transparent 1px), linear-gradient(90deg, rgba(148,163,184,0.06) 1px, transparent 1px)",
          backgroundSize: "54px 54px",
          pointerEvents: "none",
        }}
      />

      {/* Top badge + headline */}
      <div
        style={{
          position: "relative",
          zIndex: 2,
          transform: `translateY(${headerY}px)`,
          opacity: interpolate(frame, [0, 12], [0, 1], { extrapolateRight: "clamp" }),
        }}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <span
            style={{
              padding: "10px 22px",
              borderRadius: 999,
              backgroundColor: "rgba(56, 189, 248, 0.18)",
              border: "1px solid rgba(56, 189, 248, 0.45)",
              color: "#7dd3fc",
              fontSize: 24,
              fontWeight: 800,
              letterSpacing: "0.08em",
            }}
          >
            {weekLabel}
          </span>
          <span style={{ fontSize: 24, color: "#94a3b8", fontWeight: 600 }}>{dateRange}</span>
        </div>

        <h1
          style={{
            marginTop: 28,
            marginBottom: 12,
            fontSize: 68,
            fontWeight: 900,
            lineHeight: 1.12,
            letterSpacing: "-0.02em",
          }}
        >
          {title}
        </h1>
        <p style={{ margin: 0, fontSize: 30, color: "#cbd5e1", fontWeight: 500 }}>{subtitle}</p>
      </div>

      {/* Weekly Market Thermometer Grid */}
      <div
        style={{
          position: "relative",
          zIndex: 2,
          display: "grid",
          gridTemplateColumns: "1fr 1fr",
          gap: 20,
          marginTop: 18,
          marginBottom: 18,
        }}
      >
        {marketSnapshot.slice(0, 6).map((item, idx) => {
          const cardPop = spring({
            frame: Math.max(0, frame - 8 - idx * 4),
            fps,
            config: { damping: 16, stiffness: 150 },
          });
          const theme = CATEGORY_THEME[item.category] || CATEGORY_THEME.us_stock;
          return (
            <div
              key={item.symbol}
              style={{
                opacity: cardPop,
                transform: `translateY(${interpolate(cardPop, [0, 1], [24, 0])}px)`,
                backgroundColor: "rgba(15, 23, 42, 0.72)",
                border: `1px solid ${theme.border}`,
                backdropFilter: "blur(16px)",
                borderRadius: 22,
                padding: "22px 24px",
                display: "flex",
                flexDirection: "column",
                gap: 12,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
                <div>
                  <span style={{ fontSize: 28, fontWeight: 800, color: "#f8fafc" }}>{item.name}</span>
                  <span style={{ fontSize: 20, color: "#94a3b8", marginLeft: 10 }}>{item.symbol}</span>
                </div>
                <span
                  style={{
                    fontSize: 32,
                    fontWeight: 900,
                    color: item.is_up ? "#34d399" : "#f87171",
                    fontVariantNumeric: "tabular-nums",
                  }}
                >
                  {item.change_pct}
                </span>
              </div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span style={{ fontSize: 26, color: "#cbd5e1", fontVariantNumeric: "tabular-nums" }}>
                  {item.price}
                </span>
                <SparklineSvg points={item.sparkline} isUp={item.is_up} progress={lineProgress} />
              </div>
            </div>
          );
        })}
      </div>

      {/* Bottom dynamic subtitle */}
      <div style={{ position: "relative", zIndex: 2 }}>
        <SubtitleBar cues={cues} accentColor="#38bdf8" compact />
      </div>
    </AbsoluteFill>
  );
};
