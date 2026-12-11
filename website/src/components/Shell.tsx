import type { Route } from '../lib/router';
import { href } from '../lib/router';
import { formatDuration } from '../lib/format';
import { useContent } from '../state/content';
import { usePlayer, usePlayerState } from '../state/player';
//import { THEMES, useTheme } from '../state/theme';
import { PauseIcon, PlayIcon } from './Icons';
import { useEffect, useRef, useState } from 'react';
import { ExpandedPlayer } from './ExpandedPlayer';

export function Wordmark() {
  return (
    <a href={href.dashboard()} className="wordmark" aria-label="Market Intelligence Podcast — Dashboard" data-testid="link-wordmark">
      <img
        src={`${import.meta.env.BASE_URL}branding/mip-logo.png`}
        className="wm-logo"
        alt=""
        aria-hidden="true"
      />
      <span className="wm-text" aria-hidden="true">
        <span className="wm-main">Market Intelligence Podcast</span>
      </span>
    </a>
  );
}

/*
export function ThemeSelector() {
  const { theme, setTheme } = useTheme();
  return (
    <fieldset className="theme-select" data-testid="theme-selector">
      <legend className="theme-legend">Theme</legend>
      <div className="seg">
        {THEMES.map((t) => (
          <label key={t.id} className="seg-opt" title={t.description}>
            <input
              type="radio"
              name="theme"
              value={t.id}
              checked={theme === t.id}
              onChange={() => setTheme(t.id)}
              data-testid={`radio-theme-${t.id}`}
            />
            <span className="seg-face">
              <span className="swatch" style={{ background: t.swatch }} aria-hidden="true" />
              <span>{t.label}</span>
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
*/


const NAV: { name: string; to: string; match: Route['name'][] }[] = [
  { name: 'Dashboard', to: href.dashboard(), match: ['dashboard'] },
  { name: 'Briefings', to: href.briefings(), match: ['briefings', 'briefing'] },
  { name: 'Episodes', to: href.episodes(), match: ['episodes'] },
];

export function TopNav({ route }: { route: Route }) {
  return (
    <header className="topbar">
      <div className="container topbar-inner">
        <Wordmark />
        <nav className="mainnav" aria-label="Main">
          <ul>
            {NAV.map((n) => {
              const current = n.match.includes(route.name);
              return (
                <li key={n.name}>
                  <a href={n.to} aria-current={current ? 'page' : undefined} data-testid={`nav-${n.name.toLowerCase()}`}>
                    {n.name}
                  </a>
                </li>
              );
            })}
          </ul>
        </nav>
        {/* Theme selector reserved for a future light/dark toggle. */}
        {/* <ThemeSelector /> */}
      </div>
    </header>
  );
}

function NowPlayingTitle({ title }: { title: string }) {
  const containerRef = useRef<HTMLSpanElement>(null);
  const textRef = useRef<HTMLSpanElement>(null);
  const [distance, setDistance] = useState(0);

  useEffect(() => {
    const container = containerRef.current;
    const text = textRef.current;
    if (!container || !text) return;

    const measure = () => {
      setDistance(Math.max(0, text.scrollWidth - container.clientWidth));
    };

    const observer = new ResizeObserver(measure);
    observer.observe(container);
    observer.observe(text);
    measure();

    return () => observer.disconnect();
  }, [title]);

  return (
    <span
      ref={containerRef}
      className={`nowbar-title${distance > 0 ? ' is-scrolling' : ''}`}
      title={title}
      style={{
        ['--title-scroll' as string]: `-${distance}px`,
        ['--title-duration' as string]: `${Math.max(8, distance / 25 + 4)}s`,
      }}
    >
      <span ref={textRef} className="nowbar-title-text">
        {title}
      </span>
    </span>
  );
}

/**
 * Slim persistent bar, shown when an episode is loaded but its full player
 * isn't on screen (other routes, or an archive episode on the dashboard).
 */
export function NowPlayingBar({
  hiddenForEpisodeId,
}: {
  hiddenForEpisodeId: string | null;
}) {
  const s = usePlayerState();
  const player = usePlayer();
  const barRef = useRef<HTMLDivElement>(null);
  const [expandedBottom, setExpandedBottom] = useState<number | null>(null);

  if (
    !s.episode ||
    (s.episode.episodeId === hiddenForEpisodeId && expandedBottom === null)
  ) {
    return null;
  }

  const ep = s.episode;
  const pct = s.duration ? (s.currentTime / s.duration) * 100 : 0;

  return (
    <>
      <div
        ref={barRef}
        className="nowbar"
        role="region"
        aria-label="Now playing"
        data-testid="bar-now-playing"
      >
        <div
          className="nowbar-progress"
          style={{ width: `${pct}%` }}
          aria-hidden="true"
        />

        <div className="container nowbar-inner">
          <button
            type="button"
            className={`play-btn play-sm ${s.playing ? 'is-playing' : ''}`}
            onClick={() => player.toggle(ep)}
            aria-label={s.playing ? `Pause: ${ep.title}` : `Resume: ${ep.title}`}
            data-testid="button-nowbar-toggle"
          >
            {s.playing ? <PauseIcon size={14} /> : <PlayIcon size={14} />}
          </button>

          <button
            type="button"
            className="nowbar-text nowbar-open"
            aria-label={`Open player: ${ep.title}`}
            aria-haspopup="dialog"
            onClick={() => {
              const top = barRef.current?.getBoundingClientRect().top;
              setExpandedBottom(
                top == null ? 76 : window.innerHeight - top + 12,
              );
            }}
          >
            <span className="eyebrow">
              {s.playing ? 'Now playing' : 'Paused'}
            </span>
            <NowPlayingTitle title={ep.title} />
          </button>

          <span className="mono nowbar-time">
            {formatDuration(s.currentTime)} /{' '}
            {formatDuration(s.duration || ep.audioDurationSeconds)}
          </span>
        </div>
      </div>

      {expandedBottom !== null && (
        <ExpandedPlayer
          episode={ep}
          bottom={expandedBottom}
          onClose={() => setExpandedBottom(null)}
        />
      )}
    </>
  );
}

export function Footer() {
  const { state } = useContent();
  const isSample =
    state.status === 'ready' && state.manifest.isSampleContent;

  return (
    <footer className="site-footer">
      <div className="container footer-inner">
        <div className="footer-identity">
          <a
            href={href.dashboard()}
            className="footer-logo-link"
            aria-label="Market Intelligence Podcast — Dashboard" >
            <img
              src={`${import.meta.env.BASE_URL}branding/mip-logo.png`}
              className="footer-logo"
              alt=""
            />
          </a>

          <div className="footer-col">
            <p className="footer-brand">Market Intelligence Podcast</p>
            <p className="faint">
              For educational purposes only, not investment advice.
              Content is AI-generated and may contain errors.
              Verify information independently.
            </p>

            {isSample && (
              <p className="fine-print">
                Preview edition: content and audio are illustrative.
              </p>
            )}
          </div>
        </div>

        <div className="footer-actions">
          <button
            type="button"
            className="btn footer-about"
            disabled
            aria-describedby="footer-about-note"
          >
            About &amp; Contact
          </button>
          <p id="footer-about-note" className="fine-print">
            Coming soon
          </p>
        </div>
      </div>
    </footer>
  );
}