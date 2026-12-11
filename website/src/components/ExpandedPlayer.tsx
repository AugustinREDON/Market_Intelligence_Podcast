import { useEffect, useId, useRef } from 'react';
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

    dialog.showModal();
    root.style.overflow = 'hidden';

    return () => {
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
        if (!event.currentTarget.open) {
          onClose();
        }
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
        <header className="expanded-player-header">
          <span className="eyebrow">Episode player</span>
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
          <p className="expanded-player-brand">
            Market Intelligence Podcast
          </p>

          <h2 id={titleId} className="expanded-player-title">
            {episode.title}
          </h2>

          <p className="expanded-player-date">
            <time dateTime={episode.publishedAt}>
              {formatDate(episode.publishedAt, tz)}
            </time>
          </p>

          <Transport episode={episode} />

          <div className="player-actions">
            <DownloadLink episode={episode} />
          </div>
        </div>
      </div>
    </dialog>
  );
}