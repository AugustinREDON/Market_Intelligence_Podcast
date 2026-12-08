import { Children, Fragment, useId, type ReactNode } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { BriefingBlock, SourceLink } from '../content/types';
import { ExternalIcon } from './Icons';

/**
 * Renders existing structured samples and full Markdown briefings.
 * Markdown uses the site's existing link and table presentation.
 * Raw HTML is not rendered.
 */
export function safeHref(url: string): string | null {
  try {
    const u = new URL(url, document.baseURI);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.toString() : null;
  } catch {
    return null;
  }
}

const isExternal = (href: string) => {
  try {
    return new URL(href).origin !== window.location.origin;
  } catch {
    return true;
  }
};

export function ExtLink({ href, children, className }: { href: string; children: ReactNode; className?: string }) {
  const safe = safeHref(href);
  if (!safe) return <>{children}</>;
  const ext = isExternal(safe);
  return (
    <a href={safe} className={className} {...(ext ? { target: '_blank', rel: 'noopener noreferrer' } : {})}>
      {children}
      {ext && (
        <>
          <ExternalIcon className="ext-icon" />
          <span className="sr-only"> (opens in a new tab)</span>
        </>
      )}
    </a>
  );
}

const INLINE = /(\*\*[^*]+\*\*|\[[^\]]+\]\([^)\s]+\))/g;

export function Inline({ text }: { text: string }) {
  const parts = text.split(INLINE);
  return (
    <>
      {parts.map((p, i) => {
        if (!p) return null;
        if (p.startsWith('**') && p.endsWith('**')) return <strong key={i}>{p.slice(2, -2)}</strong>;
        const m = p.match(/^\[([^\]]+)\]\(([^)\s]+)\)$/);
        if (m)
          return (
            <ExtLink key={i} href={m[2]}>
              {m[1]}
            </ExtLink>
          );
        return <Fragment key={i}>{p}</Fragment>;
      })}
    </>
  );
}

const slug = (s: string) =>
  s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/(^-|-$)/g, '');

/** Signed figures get colour + an arrow glyph, so meaning never relies on colour alone. */
function Cell({ value }: { value: string }) {
  const t = value.trim();
  if (/^[+]/.test(t))
    return (
      <span className="delta pos">
        <span aria-hidden="true">▲ </span>
        {t}
      </span>
    );
  if (/^[−-]/.test(t))
    return (
      <span className="delta neg">
        <span aria-hidden="true">▼ </span>
        {t}
      </span>
    );
  return <>{t}</>;
}

type CategoryMarkdownNode = {
  type: string;
  depth?: number;
  value?: string;
  children?: CategoryMarkdownNode[];
  data?: {
    hProperties?: Record<string, unknown>;
  };
};

function remarkCategoryDividers() {
  return (tree: CategoryMarkdownNode) => {
    const categories = new Set([
      'Top Market-Moving Developments',
      'Macro, Federal Reserve, and Rates',
      'Equities and Corporate Developments',
      'Global Markets, FX, and Commodities',
      'Positioning, Volatility, and Market Internals',
    ]);

    const textOf = (node: CategoryMarkdownNode): string =>
      node.value ?? node.children?.map(textOf).join('') ?? '';

    const supportingSections = new Set([
      'market snapshot',
      'market & business radar',
      'key upcoming catalysts',
      'what investors should watch next',
      'sources',
    ]);

    let previousCategory: string | null = null;
    const nodes = tree.children ?? [];

    nodes.forEach((heading, index) => {
      if (heading.type !== 'heading' || heading.depth !== 2) return;

      if (supportingSections.has(textOf(heading).trim().toLowerCase())) {
        heading.data = {
          ...heading.data,
          hProperties: {
            ...heading.data?.hProperties,
            className: ['markdown-category-start'],
          },
        };
        previousCategory = null;
        return;
      }

      const paragraph = nodes[index + 1];
      const emphasis = paragraph?.children?.[0];

      if (
        paragraph?.type !== 'paragraph' ||
        paragraph.children?.length !== 1 ||
        emphasis?.type !== 'emphasis'
      ) {
        return;
      }

      const category = textOf(emphasis).split('·')[0].trim();
      if (!categories.has(category)) return;

      if (category !== previousCategory) {
        heading.data = {
          ...heading.data,
          hProperties: {
            ...heading.data?.hProperties,
            className: ['markdown-category-start'],
          },
        };
      }

      previousCategory = category;
    });
  };
}

/** Skip this section in the dashboard while preserving source definitions. */
function remarkHideExecutiveSummary() {
  return (tree: CategoryMarkdownNode) => {
    const textOf = (node: CategoryMarkdownNode): string =>
      node.value ?? node.children?.map(textOf).join('') ?? '';

    let skippedDepth: number | null = null;

    tree.children = (tree.children ?? []).filter((node) => {
      if (node.type === 'heading') {
        const depth = node.depth ?? 2;

        if (skippedDepth !== null && depth <= skippedDepth) {
          skippedDepth = null;
        }

        if (
          skippedDepth === null &&
          textOf(node).trim().toLowerCase() === 'executive summary'
        ) {
          skippedDepth = depth;
          return false;
        }
      }

      return (
        skippedDepth === null ||
        node.type === 'definition' ||
        node.type === 'footnoteDefinition'
      );
    });
  };
}

function MarkdownBriefing({
  text,
  hideExecutiveSummary = false,
}: {
  text: string;
  hideExecutiveSummary?: boolean;
}) {
  const instanceId = useId().replace(/:/g, '');
  const footnotePrefix = `briefing-${instanceId}-`;

  return (
    <div className="markdown-briefing">
      <Markdown
        remarkPlugins={[
          remarkGfm,
          remarkCategoryDividers,
          ...(hideExecutiveSummary ? [remarkHideExecutiveSummary] : []),
        ]}
        remarkRehypeOptions={{
          footnoteLabel: 'Sources',
          clobberPrefix: footnotePrefix,
        }}
        skipHtml
        components={{
          h1: () => null,

          h2: ({ children, id, className }) => (
            <h2
              id={id}
              className={
                className === 'sr-only'
                  ? 'sr-only'
                  : ['prose-h', className].filter(Boolean).join(' ')
              }
            >
              {children}
            </h2>
          ),

          h3: ({ children, id }) => (
            <h3 id={id} className="prose-h prose-subheading">
              {children}
            </h3>
          ),

          h4: ({ children, id }) => (
            <h4 id={id} className="prose-h prose-subheading">
              {children}
            </h4>
          ),

          p: ({ node, children }) => {
            const onlyChild =
              node?.children.length === 1 ? node.children[0] : null;

            const isSubtitle =
              onlyChild?.type === 'element' &&
              onlyChild.tagName === 'em';

            return (
              <p className={isSubtitle ? 'markdown-subtitle' : undefined}>
                {children}
              </p>
            );
          },

          a: ({ node, href, children, ...props }) => {
            void node;

            if (!href) return <>{children}</>;

            // Preserve footnote targets, backlinks and accessibility attributes.
            if (href.startsWith('#')) {
              return (
                <a {...props} href={href}>
                  {children}
                </a>
              );
            }

            return <ExtLink href={href}>{children}</ExtLink>;
          },

          ol: ({ node, children, ...props }) => {
            void node;

            return (
              <ol {...props} role="list">
                {children}
              </ol>
            );
          },

          td: ({ children, style }) => (
            <td style={style}>
              {Children.map(children, (child) => {
                if (typeof child !== 'string') return child;

                const value = child.trim();

                if (/^▲\s*\+/.test(value)) {
                  return (
                    <span className="markdown-delta markdown-delta-up">
                      {child}
                    </span>
                  );
                }

                if (/^▼\s*[−-]/.test(value)) {
                  return (
                    <span className="markdown-delta markdown-delta-down">
                      {child}
                    </span>
                  );
                }

                if (/^—\s+0(?:\.0+)?(?:%|\s*bps?)?$/.test(value)) {
                  return (
                    <span className="markdown-delta markdown-delta-flat">
                      {child}
                    </span>
                  );
                }

                return child;
              })}
            </td>
          ),

          table: ({ children }) => (
            <div className="data-table-wrap">
              <div
                className="data-table-scroll"
                tabIndex={0}
                role="region"
                aria-label="Briefing data table"
              >
                <table className="data-table markdown-table">
                  {children}
                </table>
              </div>
            </div>
          ),
        }}
      >
        {text}
      </Markdown>
    </div>
  );
}

export function BriefingBlocks({
  blocks,
  idPrefix,
  hideExecutiveSummary = false,
}: {
  blocks: BriefingBlock[];
  idPrefix: string;
  hideExecutiveSummary?: boolean;
}) {
  return (
    <>
      {blocks.map((b, i) => {
        switch (b.type) {
          case 'markdown':
            return (
              <MarkdownBriefing
                key={i}
                text={b.text}
                hideExecutiveSummary={hideExecutiveSummary}
              />
            );
          case 'heading':
            return (
              <h3 key={i} id={`${idPrefix}-${slug(b.text)}`} className="prose-h">
                {b.text}
              </h3>
            );
          case 'paragraph':
            return (
              <p key={i}>
                <Inline text={b.text} />
              </p>
            );
          case 'list': {
            const L = b.ordered ? 'ol' : 'ul';
            return (
              <L key={i}>
                {b.items.map((it, j) => (
                  <li key={j}>
                    <Inline text={it} />
                  </li>
                ))}
              </L>
            );
          }
          case 'quote':
            return (
              <blockquote key={i}>
                <p>
                  <Inline text={b.text} />
                </p>
                {b.attribution && <footer>— {b.attribution}</footer>}
              </blockquote>
            );
          case 'table':
            return (
              <figure key={i} className="data-table-wrap">
                <div className="data-table-scroll" tabIndex={0} role="region" aria-label={b.caption || 'Data table'}>
                  <table className="data-table">
                    <thead>
                      <tr>
                        {b.columns.map((c, j) => (
                          <th key={j} scope="col">
                            {c}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {b.rows.map((r, j) => (
                        <tr key={j}>
                          {r.map((c, k) =>
                            k === 0 ? (
                              <th key={k} scope="row">
                                {c}
                              </th>
                            ) : (
                              <td key={k}>
                                <Cell value={c} />
                              </td>
                            ),
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {b.caption && <figcaption>{b.caption}</figcaption>}
              </figure>
            );
          default:
            return null;
        }
      })}
    </>
  );
}

export function SourceList({ sources, isSample }: { sources: SourceLink[]; isSample: boolean }) {
  if (!sources.length) return null;
  return (
    <section className="sources" aria-label="Sources">
      <h3 className="prose-h sources-h">Sources</h3>
      {isSample && (
        <p className="sources-note">
          General reference portals for the topics covered. The sample briefing's figures are illustrative and are not taken from these pages.
        </p>
      )}
      <ol className="source-list">
        {sources.map((s) => (
          <li key={s.url}>
            <ExtLink href={s.url}>{s.label}</ExtLink>
            {s.publisher && <span className="source-pub"> — {s.publisher}</span>}
          </li>
        ))}
      </ol>
    </section>
  );
}
