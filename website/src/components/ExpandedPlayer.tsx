import { useEffect, useId, useRef, useState } from 'react';
import type { EpisodeItem } from '../content/types';
import { formatDate } from '../lib/format';
import { useContent } from '../state/content';
import { ChevronDown } from './Icons';
import { DownloadLink, Transport } from './EpisodePlayer';

export function ExpandedPlayer({
  episode,
  bottom,
  onClose,
}: {
  episode: EpisodeItem;
  bottom: number;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const titleRef = useRef<HTMLHeadingElement>(null);
const titleTextRef = useRef<HTMLSpanElement>(null);
const [titleDistance, setTitleDistance] = useState(0);

useEffect(() => {
  const container = titleRef.current;
  const text = titleTextRef.current;
  if (!container || !text) return;

  const measure = () => {
    setTitleDistance(
      Math.max(0, text.scrollWidth - container.clientWidth),
    );
  };

  const observer = new ResizeObserver(measure);
  observer.observe(container);
  observer.observe(text);
  measure();

  return () => observer.disconnect();
}, [episode.title]);
  const { state } = useContent();

  const tz =
    state.status === 'ready'
      ? state.manifest.publication.timeZone
      : 'America/Toronto';

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const root = document.documentElement;
    const previousOverflow = root.style.overflow;
    const mobile = window.matchMedia('(max-width: 719px)');

    dialog.showModal();
    root.style.overflow = 'hidden';

    // Preserve the modal while forwarding desktop wheel scrolling
    // to the page whenever the popup does not need to scroll.
    const onWheel = (event: WheelEvent) => {
      if (mobile.matches || event.ctrlKey) return;

      const target = event.target;

      if (
        target instanceof Element &&
        dialog.contains(target) &&
        target.closest('input, select, textarea')
      ) {
        return;
      }

        const rect = dialog.getBoundingClientRect();

        const inside =
        event.clientX >= rect.left &&
        event.clientX <= rect.right &&
        event.clientY >= rect.top &&
        event.clientY <= rect.bottom;

      const canScrollUp = dialog.scrollTop > 0;
      const canScrollDown =
        dialog.scrollTop + dialog.clientHeight <
        dialog.scrollHeight - 1;

      if (
        inside &&
        ((event.deltaY < 0 && canScrollUp) ||
          (event.deltaY > 0 && canScrollDown))
      ) {
        return;
      }

      event.preventDefault();

      const unit =
        event.deltaMode === 1
          ? 16
          : event.deltaMode === 2
            ? window.innerHeight
            : 1;

      window.scrollBy({
        top: event.deltaY * unit,
        left: event.deltaX * unit,
        behavior: 'instant',
      });
    };

    let start: { x: number; y: number } | null = null;
    let swipeDistance = 0;

    const onTouchStart = (event: TouchEvent) => {
      start = null;
      swipeDistance = 0;

      if (
        !mobile.matches ||
        event.touches.length !== 1 ||
        dialog.scrollTop > 0
      ) {
        return;
      }

      const target = event.target;

      // Seeking, buttons, links and speed controls keep their gestures.
      if (
        target instanceof Element &&
        target.closest('button, input, select, textarea, a, label')
      ) {
        return;
      }

      const touch = event.touches[0];
      start = { x: touch.clientX, y: touch.clientY };
    };

    const onTouchMove = (event: TouchEvent) => {
      if (!start || event.touches.length !== 1) {
        start = null;
        swipeDistance = 0;
        return;
      }

      const touch = event.touches[0];
      const dx = touch.clientX - start.x;
      const dy = touch.clientY - start.y;

      if (dy > 12 && dy > Math.abs(dx) && dialog.scrollTop <= 0) {
        if (event.cancelable) event.preventDefault();
        swipeDistance = dy;
      } else {
        swipeDistance = 0;
      }
    };

    const onTouchEnd = () => {
      if (swipeDistance >= 80) dialog.close();
      start = null;
      swipeDistance = 0;
    };

    const onTouchCancel = () => {
      start = null;
      swipeDistance = 0;
    };

    document.addEventListener('wheel', onWheel, { passive: false });
    dialog.addEventListener('touchstart', onTouchStart, {
      passive: true,
    });
    dialog.addEventListener('touchmove', onTouchMove, {
      passive: false,
    });
    dialog.addEventListener('touchend', onTouchEnd);
    dialog.addEventListener('touchcancel', onTouchCancel);

    return () => {
      document.removeEventListener('wheel', onWheel);
      dialog.removeEventListener('touchstart', onTouchStart);
      dialog.removeEventListener('touchmove', onTouchMove);
      dialog.removeEventListener('touchend', onTouchEnd);
      dialog.removeEventListener('touchcancel', onTouchCancel);
      dialog.close();
      root.style.overflow = previousOverflow;
    };
  }, []);

  return (
    <dialog
      ref={dialogRef}
      className="expanded-player"
      aria-labelledby={titleId}
      style={{ ['--expanded-bottom' as string]: `${bottom}px` }}
      onClose={(event) => {
        if (!event.currentTarget.open) onClose();
      }}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return;

        const rect = event.currentTarget.getBoundingClientRect();

        if (
          event.clientX < rect.left ||
          event.clientX > rect.right ||
          event.clientY < rect.top ||
          event.clientY > rect.bottom
        ) {
          event.currentTarget.close();
        }
      }}
    >
      <div className="expanded-player-content">
        <div className="expanded-player-first-screen">
          <header className="expanded-player-header">
            <span className="eyebrow">Currently Listening</span>

            <button
              type="button"
              className="icon-btn"
              aria-label="Close player"
              autoFocus
              onClick={() => dialogRef.current?.close()}
            >
              <ChevronDown size={24} />
            </button>
          </header>

          <div className="expanded-player-body">
            <div className="expanded-player-art" aria-hidden="true">
              <span>Market Intelligence Podcast</span>
            </div>

            <p className="expanded-player-brand">
              Market Intelligence Podcast
            </p>

            <h2
              ref={titleRef}
              id={titleId}
              className={`expanded-player-title nowbar-title${
                titleDistance > 0 ? ' is-scrolling' : ''
              }`}
              title={episode.title}
              style={{
                ['--title-scroll' as string]: `-${titleDistance}px`,
                ['--title-duration' as string]:
                  `${Math.max(8, titleDistance / 25 + 4)}s`,
              }}
            >
              <span ref={titleTextRef} className="nowbar-title-text">
                {episode.title}
              </span>
            </h2>

            <p className="expanded-player-date">
              <time dateTime={episode.publishedAt}>
                {formatDate(episode.publishedAt, tz)}
              </time>
            </p>

            <Transport episode={episode} controls="primary" />
          </div>
        </div>

        <div className="expanded-player-extras">
          <Transport episode={episode} controls="secondary" />

          <div className="player-actions">
            <DownloadLink episode={episode} />
          </div>
        </div>
      </div>
    </dialog>
  );
}