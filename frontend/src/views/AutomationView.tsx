import React, { useEffect, useState } from 'react';
import { apiGet, apiPost, TrackerHealth } from '../api/client';
import { HealthList } from '../components/Health';
import { StoragePanel } from '../components/StoragePanel';
import { Btn, Loading, Panel, inputCls } from '../components/term';

export const AutomationView: React.FC = () => {
  const [settings, setSettings] = useState<any>(null);
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState('');
  const [customBucketsText, setCustomBucketsText] = useState('');
  const [health, setHealth] = useState<TrackerHealth[] | null>(null);

  useEffect(() => {
    apiGet<{ health: TrackerHealth[] }>('/api/telemetry').then((res) => setHealth(res.health), () => {});
    apiGet('/api/settings').then((res) => {
      setSettings(res.settings);
      setCustomBucketsText((res.settings.custom_cdn_buckets || []).join(', '));
    });
  }, []);

  if (!settings) {
    return <Loading>loading watcher config</Loading>;
  }

  const save = async () => {
    setSaving(true);
    setStatusMsg('');
    try {
      const payload = {
        ...settings,
        custom_cdn_buckets: customBucketsText
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
      };
      const res = await apiPost('/api/settings', payload);
      setSettings(res.settings);
      setStatusMsg('saved, applied live');
    } catch (err) {
      setStatusMsg(`! ${err instanceof Error ? err.message : err}`);
    } finally {
      setSaving(false);
    }
  };

  const testWebhook = async () => {
    setStatusMsg('sending test discord embed…');
    try {
      const res = await apiPost('/api/webhooks/test', { discord_webhook_url: settings.discord_webhook_url });
      setStatusMsg(res.ok ? `webhook delivered (${res.message})` : `! webhook failed: ${res.message}`);
    } catch (err) {
      setStatusMsg(`! ${err instanceof Error ? err.message : err}`);
    }
  };

  return (
    <div className="space-y-3 p-3">
      <div className="flex items-center justify-between gap-3">
        <span className="text-hi">automation</span>
        <a href="/api/export/changelog" download="gtdumper-intelligence-report.md" className="lnk">
          export changelog.md
        </a>
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <Panel title="polling loops" bodyClassName="space-y-2 p-2">
          {[
            {
              enableKey: 'watch_cdn_enabled',
              intervalKey: 'cdn_hunt_interval_s',
              title: 'cdn hunter',
              desc: '0DDMMYYYY[0-9] staging buckets, n+1 sheets, 32x32 pixel diffs',
            },
            {
              enableKey: 'watch_telemetry_enabled',
              intervalKey: 'telemetry_interval_s',
              title: 'telemetry',
              desc: 'server_data.php maintenance, app store, installers, wotd',
            },
            {
              enableKey: 'watch_local_enabled',
              intervalKey: 'local_watch_interval_s',
              title: 'local install',
              desc: 'items.dat, player_tribute.dat, GameData on client update',
            },
          ].map((w) => (
            <div key={w.enableKey} className="border-b border-line pb-2 last:border-b-0 last:pb-0">
              <div className="flex items-center justify-between gap-3">
                <label className="flex cursor-pointer gap-2 hover:text-hi">
                  <input
                    type="checkbox"
                    checked={!!settings[w.enableKey]}
                    onChange={(e) => setSettings({ ...settings, [w.enableKey]: e.target.checked })}
                    className="sr-only"
                  />
                  <span className={settings[w.enableKey] ? 'text-hi' : 'text-dim'}>
                    [{settings[w.enableKey] ? 'x' : ' '}]
                  </span>
                  <span className={settings[w.enableKey] ? 'text-hi' : ''}>{w.title}</span>
                </label>
                <label className="flex items-center gap-2 text-dim">
                  every
                  <input
                    type="number"
                    min={15}
                    value={settings[w.intervalKey]}
                    onChange={(e) => setSettings({ ...settings, [w.intervalKey]: Number(e.target.value) })}
                    className={`${inputCls} w-[9ch]`}
                  />
                  s
                </label>
              </div>
              <div className="pl-[4ch] text-[12px] text-dim">{w.desc}</div>
            </div>
          ))}

          <label className="block">
            <span className="text-dim">custom cdn buckets</span>
            <input
              value={customBucketsText}
              onChange={(e) => setCustomBucketsText(e.target.value)}
              placeholder="0171220260, 0181220260"
              className={`${inputCls} w-full`}
            />
          </label>
        </Panel>

        <Panel title="webhooks" bodyClassName="space-y-2 p-2">
          <label className="block">
            <span className="text-dim">discord webhook url</span>
            <input
              type="url"
              value={settings.discord_webhook_url || ''}
              onChange={(e) => setSettings({ ...settings, discord_webhook_url: e.target.value })}
              placeholder="https://discord.com/api/webhooks/…"
              className={`${inputCls} w-full`}
            />
          </label>
          <label className="block">
            <span className="text-dim">generic json webhook url (optional)</span>
            <input
              type="url"
              value={settings.generic_webhook_url || ''}
              onChange={(e) => setSettings({ ...settings, generic_webhook_url: e.target.value })}
              placeholder="https://your-bot.example.com/hook"
              className={`${inputCls} w-full`}
            />
          </label>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Btn onClick={save} disabled={saving} active={saving}>
              {saving ? 'saving…' : 'save'}
            </Btn>
            <Btn onClick={testWebhook}>test discord</Btn>
          </div>
          <div role="status" className="text-hi">
            {statusMsg}
          </div>
        </Panel>

        <StoragePanel settings={settings} onChange={setSettings} onSave={save} saving={saving} />

        {health && (
          <Panel title="tracker health" className="self-start">
            <HealthList health={health} />
          </Panel>
        )}
      </div>
    </div>
  );
};
