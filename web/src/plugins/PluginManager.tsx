import { Fragment, useEffect, useRef, useState } from 'react';
import { pickFiles } from '../file-picker';
import { joinParts } from '../separator';
import { Check } from '../components/Check';
import { Modal, ModalBody, ModalFooter, ModalTitle } from '../components/Modal';
import { cancelScript, failure, installPlugin, readConfig, removePlugin, rescan, runScript, saveConfig, setCapability, type Capability, type CapabilityConfig, type FileOffer, type Plugin, type ScriptResult } from './api';
import { dropFrame, reply } from './bridge';
import { FrameView } from './PluginFrame';
import { addLog, addOffer, downloadOffer, isProjectOffer, offerUrl, openOffer, pluginName, refresh, reloadPages, usePlugins } from './state';
import './plugins.css';

const PERMISSIONS: Record<string, string> = { fs_read: 'Read files', fs_readwrite: 'Read and write files', network_http: 'Web access', network_socket: 'Network connections', process: 'Run programs', threading: 'Background threads' };
const TYPES: Record<string, string> = { PrinterConnection: 'Printer connection', Pages: 'Page', Analysis: 'Analysis', Importer: 'Importer', Exporter: 'Exporter',
  Visualization: 'Visualization', Script: 'Script', SlicingPipeline: 'Slicing pipeline', ResourceTexture: 'Texture' };

const permissionRows = (p: Plugin['permissions']) => Object.entries(p ?? {}).flatMap(([k, v]): [string, string][] =>
  Array.isArray(v) ? (v.length ? [[PERMISSIONS[k] ?? k, v.join(', ')]] : []) : v === true ? [[PERMISSIONS[k] ?? k, 'Yes']] : []);
const parsed = (v: unknown) => { if (typeof v !== 'string') return v ?? {}; try { return JSON.parse(v) as unknown; } catch { return v; } };
const pretty = (v: unknown) => JSON.stringify(parsed(v), null, 2);
const sync = () => refresh().catch(() => {});

function useTask() {
  const [busy, setBusy] = useState<string | null>(null), [problem, setProblem] = useState<string | null>(null);
  const run = async (label: string, what: string, task: () => Promise<unknown>, resync = true) => {
    setBusy(label);
    setProblem(null);
    try { await task(); return true; } catch (e) { setProblem(failure(what, e)); return false; } finally { setBusy(null); if (resync) void sync(); }
  };
  return { busy, problem, run };
}

function ConfigFrame({ plugin, cap, html, config, defaults, onSaved }: { plugin: string; cap: string; html: string; config: unknown; defaults: unknown; onSaved(value: unknown): void }) {
  const key = `config:${plugin}/${cap}`, current = useRef(config);
  current.current = config;
  const [doc] = useState(() => ({ text: html, n: 1 }));
  useEffect(() => () => dropFrame(key), [key]);
  const store = (id: unknown, value: unknown) => void saveConfig(plugin, cap, value).then((r) => {
    if (r.ok === false) throw new Error('The plugin didn\'t accept this configuration.');
    const saved = parsed(value);
    onSaved(saved);
    reply(key, id, { result: saved }); // the bridge hands this to every onConfig handler
  }).catch((e: unknown) => reply(key, id, { error: e instanceof Error ? e.message : String(e) }));
  return <div className="plugin-config-frame"><FrameView frameKey={key} html={doc} title={`${cap} settings`} onEvent={(kind, data, id) => {
    if (kind === 'getConfig') reply(key, id, { result: parsed(current.current) });
    else if (kind === 'saveConfig') store(id, data);
    else if (kind === 'restoreDefaults') store(id, defaults);
    else if (kind === '__open_url') offerUrl(data, plugin);
    else if (kind === '__error') addLog('error', plugin, String(data));
  }} /></div>;
}

function ConfigEditor({ plugin, cap }: { plugin: string; cap: string }) {
  const [data, setData] = useState<CapabilityConfig | null>(null), [loadError, setLoadError] = useState<string | null>(null);
  const [text, setText] = useState(''), [json, setJson] = useState(false), [saved, setSaved] = useState(false);
  const { busy, problem, run } = useTask();
  useEffect(() => {
    let live = true;
    readConfig(plugin, cap).then((c) => { if (live) { setData(c); setText(pretty(c.config)); } },
      (e: unknown) => { if (live) setLoadError(failure('Couldn\'t load the configuration', e)); });
    return () => { live = false; };
  }, [plugin, cap]);
  if (!data) return loadError ? <p className="modal-error" role="alert">{loadError}</p> : <p className="plugin-dim" role="status">Loading configuration…</p>;
  const ui = data.has_ui && !!data.html && !json;
  const edit = (next: string) => { setText(next); setSaved(false); };
  const save = () => run('Saving…', 'Couldn\'t save the configuration', async () => {
    const value: unknown = JSON.parse(text);
    if ((await saveConfig(plugin, cap, value)).ok === false) throw new Error('The plugin didn\'t accept this configuration.');
    // fresh html too: the plugin's settings page starts from the config baked into it
    setData(await readConfig(plugin, cap).catch(() => ({ ...data, config: value })));
    setSaved(true);
  }, false);
  return <div className="plugin-config">
    {ui ? <ConfigFrame plugin={plugin} cap={cap} html={data.html} config={data.config} defaults={data.default} onSaved={(config) => { setData({ ...data, config }); setText(pretty(config)); }} />
      : <textarea className="text plugin-config-text" spellCheck={false} aria-label={`${cap} configuration`} value={text} onChange={(e) => edit(e.target.value)} />}
    <div className="plugin-config-actions">
      {data.version && <span className="plugin-dim">Version {data.version}</span>}
      {data.has_ui && !!data.html && <button type="button" className="btn-ghost" onClick={() => setJson(!json)}>{json ? 'Show plugin settings' : 'Edit as JSON'}</button>}
      {!ui && <>
        <button type="button" className="btn" disabled={!!busy} onClick={() => edit(pretty(data.default))}>Use defaults</button>
        <button type="button" className="btn-primary" disabled={!!busy} onClick={() => void save()}>{busy ?? 'Save'}</button>
      </>}
      {saved && <span className="plugin-dim" role="status">Saved</span>}
    </div>
    {problem && <p className="modal-error" role="alert">{problem}</p>}
  </div>;
}

function CapabilityRow({ plugin, cap }: { plugin: Plugin; cap: Capability }) {
  const { busy, problem, run } = useTask();
  const [result, setResult] = useState<ScriptResult | null>(null), [config, setConfig] = useState(false);
  const toggle = (patch: { enabled?: boolean; pipeline_active?: boolean }) => void run('Saving…', `Couldn't change ${cap.name}`, () => setCapability(plugin.key, cap.name, patch));
  const start = () => { setResult(null); void run('Running…', `${cap.name} failed`, async () => setResult(await runScript(plugin.key, cap.name)), false); };
  return <li className="plugin-cap">
    <div className="plugin-cap-row">
      <label className="modal-check"><Check checked={cap.enabled} disabled={!!busy} onCheckedChange={(enabled) => toggle({ enabled })} /><span>{cap.name}</span></label>
      <span className="plugin-dim">{TYPES[cap.type] ?? cap.type}</span>
      {cap.type === 'SlicingPipeline' && <label className="modal-check"><Check checked={!!cap.pipeline_active} disabled={!!busy || !cap.enabled} onCheckedChange={(pipeline_active) => toggle({ pipeline_active })} />Active when exporting/sending</label>}
      <span className="plugin-cap-actions">
        {cap.type === 'Script' && <button type="button" className="btn" disabled={!!busy || !cap.enabled} onClick={start}>{busy === 'Running…' ? busy : 'Run'}</button>}
        {busy === 'Running…' && <button type="button" className="btn" onClick={() => void cancelScript(plugin.key, cap.name).catch(() => {})}>Cancel</button>}
        <button type="button" className="btn-ghost" aria-expanded={config} onClick={() => setConfig(!config)}>Configure</button>
      </span>
    </div>
    {result && <p className="plugin-result" data-status={result.status} role="status">{result.message ? `${result.status}: ${result.message}` : result.status}</p>}
    {problem && <p className="modal-error" role="alert">{problem}</p>}
    {config && <ConfigEditor plugin={plugin.key} cap={cap.name} />}
  </li>;
}

function PluginCard({ plugin: p }: { plugin: Plugin }) {
  const { busy, problem, run } = useTask();
  const [confirm, setConfirm] = useState(false);
  const permissions = permissionRows(p.permissions);
  const remove = () => void run('Removing…', `Couldn't remove ${p.name}`, () => removePlugin(p.key)).then(() => setConfirm(false));
  return <section className="plugin-card" aria-label={p.name}>
    <div className="plugin-card-head">
      <div className="plugin-card-name"><strong>{p.name}</strong><span className="plugin-dim">{joinParts([p.version && `v${p.version}`, p.author])}</span></div>
      <span className="plugin-status" data-status={p.status}>{p.status}</span>
      {confirm ? <span className="plugin-confirm" role="group" aria-label={`Remove ${p.name}`}>
        <span>Remove {p.name}?</span>
        <button type="button" className="btn-danger" disabled={!!busy} onClick={remove}>{busy ?? 'Remove'}</button>
        <button type="button" className="btn" disabled={!!busy} onClick={() => setConfirm(false)}>Cancel</button>
      </span> : <button type="button" className="btn" onClick={() => setConfirm(true)}>Remove…</button>}
    </div>
    {p.description && <p className="plugin-description">{p.description}</p>}
    {p.error && <details className="plugin-error"><summary>Error details</summary><pre>{p.error}</pre></details>}
    {permissions.length > 0 && <dl className="modal-grid plugin-perms">{permissions.map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{v}</dd></Fragment>)}</dl>}
    {p.capabilities.length > 0 && <ul className="plugin-caps">{p.capabilities.map((c) => <CapabilityRow key={c.name} plugin={p} cap={c} />)}</ul>}
    {problem && <p className="modal-error" role="alert">{problem}</p>}
  </section>;
}

const fileSize = (n: number) => n < 1e6 ? `${Math.max(1, Math.round(n / 1e3))} KB` : `${(n / 1e6).toFixed(1)} MB`;

function Offers({ close }: { close(): void }) {
  const offers = usePlugins((s) => s.offers);
  if (!offers.length) return null;
  return <section className="plugin-card" aria-label="Files from plugins">
    <strong>Files from plugins</strong>
    <ul className="plugin-caps">{[...offers].reverse().map((o: FileOffer) => <li key={o.id} className="plugin-cap-row">
      <span className="plugin-offer-name">{o.name}</span>
      <span className="plugin-dim">{joinParts([pluginName(o.plugin), fileSize(o.size), new Date(o.at).toLocaleTimeString()])}</span>
      <span className="plugin-cap-actions">
        {isProjectOffer(o) && <button type="button" className="btn" onClick={() => { close(); void openOffer(o); }}>Open project</button>}
        {o.kind === 'model' && <button type="button" className="btn" onClick={() => { close(); void addOffer(o); }}>Add to plate</button>}
        <button type="button" className="btn" onClick={() => void downloadOffer(o)}>Download</button>
      </span>
    </li>)}</ul>
  </section>;
}

export default function PluginManager({ close }: { close(): void }) {
  const plugins = usePlugins((s) => s.plugins), running = usePlugins((s) => s.running), error = usePlugins((s) => s.error), logs = usePlugins((s) => s.logs);
  const { busy, problem, run } = useTask();
  useEffect(() => { void sync(); }, []);
  const install = () => pickFiles('.py,.whl', (files) => run(`Installing ${files[0].name}…`, `Couldn't install ${files[0].name}`, async () => {
    if (!/\.(py|whl)$/i.test(files[0].name)) throw new Error('Choose a .py or .whl plugin file.');
    await installPlugin(files[0]);
  }));
  return <Modal size="xl" label="Plugins" onClose={close}>
    <ModalTitle title="Plugins" onClose={close} />
    <ModalBody className="plugin-manager">
      {(!running || error) && <p className="modal-error" role="alert">{error || 'The plugin host isn\'t running.'}</p>}
      {problem && <p className="modal-error" role="alert">{problem}</p>}
      {plugins.map((p) => <PluginCard key={p.key} plugin={p} />)}
      {!plugins.length && <p className="plugin-dim">No plugins installed. Install an OrcaSlicer plugin (.py or .whl) to get started.</p>}
      <Offers close={close} />
      {logs.length > 0 && <details className="plugin-log"><summary>Log</summary>
        <pre>{logs.map((l) => `${new Date(l.at).toLocaleTimeString()} ${l.level}${l.plugin ? ` [${pluginName(l.plugin)}]` : ''} ${l.text}`).join('\n')}</pre></details>}
    </ModalBody>
    <ModalFooter lead={busy}>
      <button type="button" className="btn" disabled={!!busy} onClick={() => void run('Rescanning…', 'Couldn\'t rescan plugins', async () => { await rescan(); reloadPages(); })}>Rescan</button>
      <button type="button" className="btn" disabled={!!busy} onClick={install}>Install…</button>
      <button type="button" className="btn-primary" onClick={close}>Close</button>
    </ModalFooter>
  </Modal>;
}
