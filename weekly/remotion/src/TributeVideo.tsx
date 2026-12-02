import React from "react";
import {
  AbsoluteFill,
  Audio,
  Img,
  Sequence,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { FONT_STACK, ResolvedShot, SubtitleCue, WeeklyBriefingProps, WeeklyNewsItem } from "./types";
import { SubtitleBar } from "./components/SubtitleBar";

const GOLD = "#d4af37";
const GOLD_SOFT = "rgba(212, 175, 55, 0.22)";
const GOLD_BORDER = "rgba(212, 175, 55, 0.48)";
const FILM_FILTER = "grayscale(58%) contrast(1.06) sepia(14%) brightness(0.92)";

const TributeIntro: React.FC<{
  weekLabel: string;
  dateRange: string;
  title: string;
  subtitle: string;
  audio: string;
  portrait?: string | null;
  cues: SubtitleCue[];
  durationInFrames: number;
}> = ({ weekLabel, dateRange, title, subtitle, audio, portrait, cues, durationInFrames }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const scale = interpolate(frame, [0, durationInFrames], [1.0, 1.09], {
    extrapolateRight: "clamp",
  });
  const fade = interpolate(frame, [0, 20], [0, 1], { extrapolateRight: "clamp" });
  const titleSpring = spring({ frame: Math.max(0, frame - 8), fps, config: { damping: 18, stiffness: 100 } });

  return (
    <AbsoluteFill style={{ backgroundColor: "#060608", fontFamily: FONT_STACK, color: "#f8fafc" }}>
      <Audio src={staticFile(audio)} />

      {portrait ? (
        <AbsoluteFill style={{ opacity: fade }}>
          <Img
            src={staticFile(portrait)}
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              objectPosition: "center 18%",
              filter: FILM_FILTER,
              transform: `scale(${scale})`,
            }}
          />
        </AbsoluteFill>
      ) : null}

      <AbsoluteFill
        style={{
          background:
            "linear-gradient(180deg, rgba(6,6,8,0.58) 0%, rgba(6,6,8,0.22) 34%, rgba(6,6,8,0.68) 64%, rgba(6,6,8,0.96) 88%, #060608 100%)",
        }}
      />

      <AbsoluteFill
        style={{
          padding: "70px 60px 54px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
        }}
      >
        {/* Top subtle memorial header */}
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", opacity: fade }}>
          <span
            style={{
              padding: "8px 20px",
              borderRadius: 999,
              backgroundColor: GOLD_SOFT,
              border: `1px solid ${GOLD_BORDER}`,
              color: GOLD,
              fontSize: 22,
              fontWeight: 700,
              letterSpacing: "0.14em",
            }}
          >
            {weekLabel}
          </span>
          <span style={{ fontSize: 24, color: "#cbd5e1", fontWeight: 600, letterSpacing: "0.08em" }}>
            {dateRange}
          </span>
        </div>

        {/* Center-lower memorial title */}
        <div
          style={{
            marginTop: "auto",
            marginBottom: 28,
            textAlign: "center",
            opacity: titleSpring,
            transform: `translateY(${interpolate(titleSpring, [0, 1], [28, 0])}px)`,
          }}
        >
          <div
            style={{
              width: 84,
              height: 2,
              backgroundColor: GOLD,
              margin: "0 auto 24px",
            }}
          />
          <h1
            style={{
              margin: 0,
              fontSize: 78,
              fontWeight: 900,
              letterSpacing: "0.06em",
              color: "#ffffff",
              textShadow: "0 10px 34px rgba(0,0,0,0.6)",
            }}
          >
            {title}
          </h1>
          <p
            style={{
              margin: "18px 0 0",
              fontSize: 32,
              fontWeight: 500,
              color: GOLD,
              letterSpacing: "0.08em",
            }}
          >
            {subtitle}
          </p>
        </div>

        <SubtitleBar cues={cues} accentColor={GOLD} compact />
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

const TributeChapter: React.FC<{
  item: WeeklyNewsItem;
  index: number;
  totalItems: number;
}> = ({ item, index, totalItems }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const shots: ResolvedShot[] =
    item.shots && item.shots.length > 0
      ? item.shots
      : [{ image: null, width: 0, height: 0, layout: "cinematic" }];
  const shotLen = Math.max(1, Math.floor(item.durationInFrames / shots.length));
  const activeShotIdx = Math.min(shots.length - 1, Math.floor(frame / shotLen));
  const activeShot = shots[activeShotIdx];
  const shotLocalFrame = frame - activeShotIdx * shotLen;

  const shotOpacity = interpolate(shotLocalFrame, [0, 16], [0, 1], { extrapolateRight: "clamp" });
  const kbScale = interpolate(shotLocalFrame, [0, shotLen], [1.0, 1.08], { extrapolateRight: "clamp" });
  const cardSpring = spring({ frame: Math.max(0, frame - 8), fps, config: { damping: 18, stiffness: 120 } });
  const isSplit = activeShot.layout === "split";

  const TopBar = (
    <div style={{ width: "100%", zIndex: 10 }}>
      <div style={{ display: "flex", gap: 10, marginBottom: 22 }}>
        {Array.from({ length: totalItems }).map((_, i) => {
          const filled =
            i < index ? 1 : i === index ? Math.min(1, frame / Math.max(1, item.durationInFrames)) : 0;
          return (
            <div
              key={i}
              style={{
                flex: 1,
                height: 4,
                borderRadius: 999,
                backgroundColor: "rgba(255,255,255,0.2)",
                overflow: "hidden",
              }}
            >
              <div
                style={{
                  width: `${(filled * 100).toFixed(1)}%`,
                  height: "100%",
                  backgroundColor: i === index ? GOLD : "rgba(248,250,252,0.8)",
                }}
              />
            </div>
          );
        })}
      </div>

      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16 }}>
        <span
          style={{
            padding: "8px 20px",
            borderRadius: 999,
            backgroundColor: GOLD_SOFT,
            border: `1px solid ${GOLD_BORDER}`,
            color: GOLD,
            fontSize: 22,
            fontWeight: 800,
            letterSpacing: "0.06em",
            whiteSpace: "nowrap",
          }}
        >
          {item.tag}
        </span>
        <span style={{ fontSize: 22, color: "rgba(248,250,252,0.72)", fontWeight: 700, whiteSpace: "nowrap" }}>
          {String(index + 1).padStart(2, "0")} / {String(totalItems).padStart(2, "0")}
        </span>
      </div>
    </div>
  );

  if (isSplit) {
    const splitScale = interpolate(shotLocalFrame, [0, shotLen], [1.0, 1.04], { extrapolateRight: "clamp" });
    return (
      <AbsoluteFill
        style={{
          backgroundColor: "#08080b",
          fontFamily: FONT_STACK,
          color: "#f8fafc",
          padding: "52px 54px 48px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
        }}
      >
        <Audio src={staticFile(item.audio)} />
        {TopBar}

        <div
          style={{
            position: "relative",
            width: "100%",
            height: 620,
            borderRadius: 24,
            overflow: "hidden",
            border: `1.5px solid ${GOLD_BORDER}`,
            backgroundColor: "#0d0d12",
            marginTop: 22,
            opacity: shotOpacity,
            boxShadow: "0 24px 60px rgba(0,0,0,0.65)",
          }}
        >
          {activeShot.image ? (
            <>
              <Img
                src={staticFile(activeShot.image)}
                style={{
                  position: "absolute",
                  inset: -24,
                  width: "calc(100% + 48px)",
                  height: "calc(100% + 48px)",
                  objectFit: "cover",
                  filter: "blur(28px) grayscale(70%) brightness(0.35)",
                  transform: "scale(1.1)",
                }}
              />
              <div
                style={{
                  position: "absolute",
                  inset: 22,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  transform: `scale(${splitScale})`,
                }}
              >
                <Img
                  src={staticFile(activeShot.image)}
                  style={{
                    maxWidth: "100%",
                    maxHeight: "100%",
                    objectFit: "contain",
                    borderRadius: 14,
                    filter: FILM_FILTER,
                    boxShadow: "0 14px 40px rgba(0,0,0,0.6)",
                  }}
                />
              </div>
            </>
          ) : null}

          {item.metric_value ? (
            <div
              style={{
                position: "absolute",
                bottom: 20,
                right: 20,
                padding: "12px 22px",
                borderRadius: 14,
                backgroundColor: "rgba(6, 6, 10, 0.85)",
                border: `1px solid ${GOLD_BORDER}`,
                display: "flex",
                alignItems: "baseline",
                gap: 10,
              }}
            >
              <span style={{ fontSize: 38, fontWeight: 900, color: GOLD }}>{item.metric_value}</span>
              {item.metric_label ? (
                <span style={{ fontSize: 21, color: "#cbd5e1", fontWeight: 600 }}>{item.metric_label}</span>
              ) : null}
            </div>
          ) : null}
        </div>

        <div style={{ flex: 1, display: "flex", flexDirection: "column", justifyContent: "space-between", paddingTop: 26 }}>
          <div style={{ opacity: cardSpring, transform: `translateY(${interpolate(cardSpring, [0, 1], [22, 0])}px)` }}>
            <h2 style={{ margin: 0, fontSize: 48, fontWeight: 900, lineHeight: 1.2, color: "#ffffff" }}>
              {item.title}
            </h2>
            {item.subtitle ? (
              <p style={{ margin: "12px 0 0", fontSize: 26, color: "#cbd5e1", lineHeight: 1.4, fontWeight: 500 }}>
                {item.subtitle}
              </p>
            ) : null}
          </div>
          <SubtitleBar cues={item.cues} highlights={item.highlights} accentColor={GOLD} compact />
        </div>
      </AbsoluteFill>
    );
  }

  return (
    <AbsoluteFill style={{ backgroundColor: "#060608", fontFamily: FONT_STACK, color: "#f8fafc", overflow: "hidden" }}>
      <Audio src={staticFile(item.audio)} />

      {activeShot.image ? (
        <AbsoluteFill style={{ opacity: shotOpacity }}>
          <Img
            src={staticFile(activeShot.image)}
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              objectPosition: activeShot.object_position || "center 22%",
              filter: FILM_FILTER,
              transform: `scale(${kbScale})`,
            }}
          />
        </AbsoluteFill>
      ) : null}

      <AbsoluteFill
        style={{
          background:
            "linear-gradient(180deg, rgba(6,6,8,0.72) 0%, rgba(6,6,8,0.16) 34%, rgba(6,6,8,0.56) 60%, rgba(6,6,8,0.95) 86%, #060608 100%)",
        }}
      />

      <AbsoluteFill
        style={{
          padding: "54px 54px 48px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
        }}
      >
        {TopBar}

        <div
          style={{
            marginTop: "auto",
            marginBottom: 24,
            opacity: cardSpring,
            transform: `translateY(${interpolate(cardSpring, [0, 1], [26, 0])}px)`,
            backgroundColor: "rgba(10, 10, 14, 0.72)",
            border: `1px solid ${GOLD_BORDER}`,
            backdropFilter: "blur(16px)",
            borderRadius: 24,
            padding: "28px 34px",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 22 }}>
            <div style={{ flex: 1 }}>
              {activeShot.caption_badge ? (
                <div style={{ fontSize: 22, fontWeight: 700, color: GOLD, marginBottom: 8 }}>
                  {activeShot.caption_badge}
                </div>
              ) : null}
              <h2 style={{ margin: 0, fontSize: 48, fontWeight: 900, lineHeight: 1.2, color: "#ffffff" }}>
                {item.title}
              </h2>
            </div>
            {item.metric_value ? (
              <div style={{ textAlign: "right", flexShrink: 0, paddingLeft: 20, borderLeft: `1px solid ${GOLD_BORDER}` }}>
                <div style={{ fontSize: 50, fontWeight: 900, color: GOLD, lineHeight: 1.05 }}>
                  {item.metric_value}
                </div>
                {item.metric_label ? (
                  <div style={{ fontSize: 21, color: "#cbd5e1", marginTop: 6, fontWeight: 600 }}>
                    {item.metric_label}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
          {item.subtitle ? (
            <p style={{ margin: "14px 0 0", fontSize: 26, color: "#cbd5e1", lineHeight: 1.4, fontWeight: 500 }}>
              {item.subtitle}
            </p>
          ) : null}
        </div>

        <SubtitleBar cues={item.cues} highlights={item.highlights} accentColor={GOLD} />
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

const TributeOutro: React.FC<{
  audio: string;
  cta: string;
  cues: SubtitleCue[];
  portrait?: string | null;
  quote?: string;
  durationInFrames: number;
}> = ({ audio, cta, cues, portrait, quote, durationInFrames }) => {
  const frame = useCurrentFrame();
  const fade = interpolate(frame, [0, 24], [0, 1], { extrapolateRight: "clamp" });
  const scale = interpolate(frame, [0, durationInFrames], [1.02, 1.08], { extrapolateRight: "clamp" });

  return (
    <AbsoluteFill style={{ backgroundColor: "#050507", fontFamily: FONT_STACK, color: "#f8fafc" }}>
      <Audio src={staticFile(audio)} />

      {portrait ? (
        <AbsoluteFill style={{ opacity: fade * 0.42 }}>
          <Img
            src={staticFile(portrait)}
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              objectPosition: "center 18%",
              filter: "grayscale(100%) contrast(1.1) brightness(0.75)",
              transform: `scale(${scale})`,
            }}
          />
        </AbsoluteFill>
      ) : null}

      <AbsoluteFill
        style={{
          background:
            "radial-gradient(circle at 50% 35%, rgba(6,6,8,0.28) 0%, rgba(5,5,7,0.88) 70%, #050507 100%)",
        }}
      />

      <AbsoluteFill
        style={{
          padding: "90px 64px 54px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          alignItems: "center",
          textAlign: "center",
          opacity: fade,
        }}
      >
        <div style={{ fontSize: 24, letterSpacing: "0.22em", color: GOLD, fontWeight: 700 }}>
          IN MEMORIAM · 1930 – 2026
        </div>

        <div style={{ maxWidth: 900 }}>
          <div style={{ fontSize: 64, color: GOLD, lineHeight: 1, marginBottom: 18 }}>“</div>
          <div
            style={{
              fontSize: 44,
              fontWeight: 800,
              lineHeight: 1.48,
              color: "#ffffff",
              letterSpacing: "0.02em",
            }}
          >
            {quote || "你应该先写好自己的讣告，然后想办法让自己活得配得上这篇讣告。"}
          </div>
          <div style={{ width: 96, height: 2, backgroundColor: GOLD, margin: "36px auto 24px" }} />
          <div style={{ fontSize: 32, fontWeight: 700, color: GOLD, letterSpacing: "0.08em" }}>
            Warren Edward Buffett
          </div>
          <div style={{ fontSize: 24, color: "#94a3b8", marginTop: 10, letterSpacing: "0.1em" }}>
            1930.08.30 – 2026.12.01 · REST IN PEACE
          </div>
        </div>

        <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: 16 }}>
          <SubtitleBar cues={cues} accentColor={GOLD} compact />
          <div style={{ fontSize: 24, color: "#94a3b8", fontWeight: 600, letterSpacing: "0.06em" }}>
            {cta}
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

export const TributeVideo: React.FC<WeeklyBriefingProps & { introImage?: string | null; outroQuote?: string }> = (
  props
) => {
  let cursor = 0;
  const introStart = cursor;
  cursor += props.intro.durationInFrames;

  const schedules = props.items.map((item) => {
    const start = cursor;
    cursor += item.durationInFrames;
    return { item, start };
  });

  const outroStart = cursor;

  return (
    <AbsoluteFill style={{ backgroundColor: "#050507" }}>
      {props.bgmAudio ? <Audio src={staticFile(props.bgmAudio)} volume={0.18} /> : null}

      <Sequence from={introStart} durationInFrames={props.intro.durationInFrames}>
        <TributeIntro
          weekLabel={props.weekLabel}
          dateRange={props.dateRange}
          title={props.title}
          subtitle={props.subtitle}
          audio={props.intro.audio}
          portrait={props.introImage}
          cues={props.intro.cues}
          durationInFrames={props.intro.durationInFrames}
        />
      </Sequence>

      {schedules.map(({ item, start }, idx) => (
        <Sequence key={item.id} from={start} durationInFrames={item.durationInFrames}>
          <TributeChapter item={item} index={idx} totalItems={props.items.length} />
        </Sequence>
      ))}

      <Sequence from={outroStart} durationInFrames={props.outro.durationInFrames}>
        <TributeOutro
          audio={props.outro.audio}
          cta={props.outro.cta}
          cues={props.outro.cues}
          portrait={props.introImage}
          quote={props.outroQuote}
          durationInFrames={props.outro.durationInFrames}
        />
      </Sequence>
    </AbsoluteFill>
  );
};
