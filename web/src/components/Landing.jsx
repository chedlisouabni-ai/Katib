import {
  ArrowRight,
  ArrowUpRight,
  HardDrive,
  Link2,
  Lock,
  Mic,
  Play,
  Quote,
  ShieldCheck,
} from "lucide-react";

import Aurora from "../reactbits/Aurora.jsx";
import ShinyText from "../reactbits/ShinyText.jsx";
import SpotlightCard from "../reactbits/SpotlightCard.jsx";
import { Eyebrow, Waveform } from "./common.jsx";

const FEATURES = [
  {
    icon: Mic,
    title: "Every phrase, stamped.",
    body: "Whisper turns the room into a timestamped transcript on this computer. Punctuation and timings included, uploads untouched.",
    meta: "Faster-whisper · local",
  },
  {
    icon: Quote,
    title: "Every claim, sourced.",
    body: "Decisions and action items arrive with the exact sentence behind them. If a quote cannot be found in the transcript, the claim is dropped.",
    meta: "Verbatim evidence",
  },
  {
    icon: HardDrive,
    title: "Every byte, at home.",
    body: "Audio, transcripts, minutes and the spoken brief stay in a local folder. No accounts, no uploads, no telemetry, no hidden calls.",
    meta: "Offline by design",
  },
];

export function Hero({ onDemo, busy }) {
  return (
    <section className="hero" id="top">
      <div className="hero-aurora-wrap" aria-hidden="true">
        <Aurora
          className="hero-aurora"
          colorStops={["#210509", "#b91c1c", "#e11d48"]}
          amplitude={0.85}
          blend={0.82}
          speed={0.55}
          height={0.5}
          scale={1.1}
          glow={0.55}
          brightness={0.62}
          layers={2}
          opacity={0.62}
          mouseInteraction
          intro
        />
      </div>

      <div className="shell hero-inner">
        <div className="hero-copy">
          <Eyebrow>Local meeting secretary</Eyebrow>
          <h1 className="hero-title">
            Meetings end.
            <br />
            The minutes are
            <br />
            <em className="shine-line">
              <ShinyText
                text="already written."
                color="#f1f1f3"
                shineColor="#ff5a5f"
                speed={4.6}
                shineWidth={26}
                softness={0.86}
                glow={0.16}
                angle={110}
              />
            </em>
          </h1>
          <p className="hero-lede">
            Katib listens on your machine, timestamps every phrase, and ties each decision to the
            words that produced it. A quiet, reliable record of the meeting.
          </p>

          <div className="hero-actions">
            <a className="btn btn-primary" href="#workspace">
              Start a meeting
              <ArrowRight size={16} />
            </a>
            <button type="button" className="btn btn-secondary" onClick={onDemo} disabled={busy}>
              <Play size={14} fill="currentColor" />
              Run the demo
            </button>
          </div>

          <div className="hero-notes">
            <span>
              <ShieldCheck size={14} /> On this device
            </span>
            <span>
              <Link2 size={14} /> Evidence-linked
            </span>
            <span>
              <Lock size={14} /> No account needed
            </span>
          </div>
        </div>

        <div className="preview-wrap">
          <SpotlightCard
            className="preview-card"
            spotlightColor="#ff4d4f"
            intensity={0.16}
            borderGlow={0.35}
            softness={0.78}
            spotlightSize={280}
            style={{
              "--spotlight-card-surface": "#0e0e11",
              "--spotlight-card-border": "rgba(255,255,255,0.09)",
              "--spotlight-card-shadow": "0 34px 80px -40px rgba(0,0,0,0.9)",
            }}
          >
            <div className="preview-head">
              <span className="preview-label">
                <span className="live-dot" aria-hidden="true" />
                Sample minutes
              </span>
              <span className="preview-time">00:42</span>
            </div>

            <h3 className="preview-title">Club Board, Workshop Planning</h3>
            <p className="preview-meta">9 Nov 2026 · 1m 08s · English</p>

            <div className="preview-rule" />

            <div className="preview-block">
              <span className="preview-kicker">Decision</span>
              <p className="preview-decision">Move the workshop to December 5th.</p>
              <blockquote className="preview-quote">
                “That&apos;s too close. The venue needs more notice. Let&apos;s move the workshop to
                December 5th.”
                <span className="preview-stamp">[00:08]</span>
              </blockquote>
            </div>

            <div className="preview-block">
              <span className="preview-kicker">Action</span>
              <div className="preview-action">
                <span className="preview-num">01</span>
                <span className="preview-task">
                  <strong>Book the venue</strong>
                  <span>Sami · due 20 Nov</span>
                </span>
                <span className="preview-sourced">sourced</span>
              </div>
            </div>

            <div className="preview-foot">
              <Waveform bars={22} />
              <span>Spoken brief · local voice</span>
            </div>
          </SpotlightCard>
          <span className="device-stamp">
            <Lock size={11} />
            Rendered on this machine
          </span>
        </div>
      </div>
    </section>
  );
}

export function Features() {
  return (
    <section className="features" aria-label="How Katib works">
      <div className="shell">
        <div className="feature-grid">
          {FEATURES.map(({ icon: Icon, title, body, meta }) => (
            <SpotlightCard
              key={title}
              className="feature-card"
              spotlightColor="#ef4444"
              intensity={0.1}
              borderGlow={0.22}
              softness={0.8}
              style={{
                "--spotlight-card-surface": "#0c0c0f",
                "--spotlight-card-border": "rgba(255,255,255,0.075)",
                "--spotlight-card-shadow": "none",
              }}
            >
              <span className="feature-icon">
                <Icon size={18} />
              </span>
              <h3>{title}</h3>
              <p>{body}</p>
              <span className="feature-meta">
                <span className="meta-rule" aria-hidden="true" />
                {meta}
              </span>
            </SpotlightCard>
          ))}
        </div>
      </div>
    </section>
  );
}

export function Method() {
  const steps = [
    {
      number: "01",
      title: "Listen",
      body: "Whisper transcribes the recording locally, phrase by phrase, with a timestamp on every line.",
    },
    {
      number: "02",
      title: "Extract",
      body: "A local language model pulls out the summary, decisions, owners and deadlines from the transcript.",
    },
    {
      number: "03",
      title: "Verify",
      body: "Each claim is checked against the words that were actually spoken. Unsupported claims are removed.",
    },
    {
      number: "04",
      title: "Brief",
      body: "Minutes are written to Markdown and a short spoken brief is synthesized with a local voice.",
    },
  ];

  const limits = [
    "Send your audio to a cloud service",
    "Guess people's names from their voices (you name the groups yourself)",
    "Keep a quote it cannot find in the transcript",
  ];

  return (
    <section className="method-section" id="method">
      <div className="shell">
        <div className="method-head">
          <div>
            <Eyebrow>The method</Eyebrow>
            <h2 className="section-title">
              No magic.
              <br />
              Just receipts.
            </h2>
          </div>
          <p className="section-description method-lede">
            The transcript is the source of truth. Everything Katib writes has to survive a check
            against it, which is why the result reads like minutes and not a confident guess.
          </p>
        </div>

        <div className="steps">
          {steps.map((step) => (
            <div className="step" key={step.number}>
              <span className="step-number">{step.number}</span>
              <h3>{step.title}</h3>
              <p>{step.body}</p>
            </div>
          ))}
        </div>

        <div className="limits">
          <div className="limits-copy">
            <span className="limits-kicker">What it won&apos;t do</span>
            <h3>A short leash, on purpose.</h3>
          </div>
          <ul>
            {limits.map((limit) => (
              <li key={limit}>
                <span className="limit-x" aria-hidden="true">
                  ×
                </span>
                {limit}
              </li>
            ))}
          </ul>
          <a className="text-link" href="#workspace">
            Put it to work
            <ArrowUpRight size={15} />
          </a>
        </div>
      </div>
    </section>
  );
}
