import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { readHtml } from './api';
import { attachFrame, frameLoaded, type FrameHandler } from './bridge';

export function FrameView({ frameKey, html, title, onEvent }: { frameKey: string; html: { text: string; n: number }; title: string; onEvent: FrameHandler }) {
  const ref = useRef<HTMLIFrameElement>(null), handler = useRef(onEvent);
  handler.current = onEvent;
  useLayoutEffect(() => ref.current ? attachFrame(frameKey, ref.current, (kind, data, id) => handler.current(kind, data, id)) : undefined, [frameKey, html.n]);
  return <iframe key={html.n} ref={ref} className="plugin-iframe" title={title} sandbox="allow-scripts allow-forms allow-downloads allow-modals" referrerPolicy="no-referrer" srcDoc={html.text}
    onLoad={(e) => frameLoaded(frameKey, e.currentTarget)} />;
}

export function PluginFrame({ frameKey, path, title, reload = 0, onEvent }: { frameKey: string; path: string; title: string; reload?: number; onEvent: FrameHandler }) {
  const [html, setHtml] = useState<{ text: string; n: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    readHtml(path).then((text) => { if (live) setHtml((h) => ({ text, n: (h?.n ?? 0) + 1 })); },
      (e: unknown) => { if (live) setError(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [path, reload, retry]);
  return <div className="plugin-frame">
    {html && <FrameView frameKey={frameKey} html={html} title={title} onEvent={onEvent} />}
    {!html && !error && <div className="plugin-frame-note" role="status">Loading…</div>}
    {error && <div className="plugin-frame-note" role="alert"><p>{error}</p><button type="button" className="btn" onClick={() => setRetry((n) => n + 1)}>Retry</button></div>}
  </div>;
}
