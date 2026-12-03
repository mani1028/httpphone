import { useState } from 'react'
import type { Channel, Status } from './api'
import { Icon, icons, pageIcon } from './ui'

type Language = 'curl' | 'python' | 'node'
const languages: { id: Language; name: string }[] = [
  { id: 'curl', name: 'curl / Bash' }, { id: 'python', name: 'Python' }, { id: 'node', name: 'Node.js' },
]
const channels: { id: Channel; name: string; page: string }[] = [
  { id: 'sms', name: 'SMS', page: 'SMS' }, { id: 'voice', name: 'Voice', page: 'Voice' },
  { id: 'whatsapp', name: 'WhatsApp', page: 'WhatsApp' },
]
const testNumber = '+12025550123'

function simulatorExample(channel: Channel, lang: Language) {
  const path = channel === 'voice' ? '/v1/calls' : '/v1/messages'
  const payload = channel === 'voice'
    ? { provider: 'simulator', recipient: testNumber }
    : { channel, provider: 'simulator', recipient: testNumber, text: 'HTTPPhone test' }
  if (lang === 'curl') {
    return [
      'curl -sS --fail-with-body --max-time 15 \\',
      '  "$HTTPPHONE_API_BASE_URL' + path + '" \\',
      '  -H "Authorization: Bearer $HTTPPHONE_API_KEY" \\',
      '  -H "Idempotency-Key: $HTTPPHONE_REQUEST_ID" \\',
      '  -H "Content-Type: application/json" \\',
      "  --data '" + JSON.stringify(payload) + "'",
    ].join('\n')
  }
  const body = JSON.stringify(payload, null, 2)
  if (lang === 'python') {
    return [
      'import json, os',
      'from urllib.request import Request, urlopen',
      '',
      'base = os.environ["HTTPPHONE_API_BASE_URL"].rstrip("/")',
      'payload = ' + body,
      'request = Request(base + "' + path + '", method="POST",',
      '    data=json.dumps(payload).encode(), headers={',
      '        "Authorization": "Bearer " + os.environ["HTTPPHONE_API_KEY"],',
      '        "Idempotency-Key": os.environ["HTTPPHONE_REQUEST_ID"],',
      '        "Content-Type": "application/json",',
      '    })',
      'with urlopen(request, timeout=15) as response:',
      '    print(json.dumps(json.load(response)))',
    ].join('\n')
  }
  return [
    'const base = process.env.HTTPPHONE_API_BASE_URL.replace(/\\/$/, "");',
    'const payload = ' + body + ';',
    'const res = await fetch(base + "' + path + '", {',
    '  method: "POST",',
    '  headers: {',
    '    Authorization: "Bearer " + process.env.HTTPPHONE_API_KEY,',
    '    "Idempotency-Key": process.env.HTTPPHONE_REQUEST_ID,',
    '    "Content-Type": "application/json",',
    '  },',
    '  body: JSON.stringify(payload),',
    '  signal: AbortSignal.timeout(15000),',
    '});',
    'if (!res.ok) throw new Error(await res.text());',
    'console.log(JSON.stringify(await res.json()));',
  ].join('\n')
}

function CopyBlock({ title, code }: { title: string; code: string }) {
  const [result, setResult] = useState('')
  return <div className="sample-block">
    <div className="sample-head">
      <strong>{title}</strong>
      <button type="button" className="secondary" onClick={async () => {
        try {
          await navigator.clipboard.writeText(code)
          setResult('Copied')
        } catch {
          setResult('Copy unavailable. Select the code to copy it manually.')
        }
      }}><Icon as={icons.copy} size={15} />Copy</button>
    </div>
    {result && <p className="sample-copy-result" role="status">{result}</p>}
    <pre tabIndex={0} aria-label={title}><code>{code}</code></pre>
  </div>
}

function Step({ step, title, children }: { step: number; title: string; children: React.ReactNode }) {
  return <section className="panel integrate-step" aria-labelledby={'integrate-step-' + step}>
    <div className="integrate-step-head">
      <span className="integrate-step-number" aria-hidden="true">{step}</span>
      <h2 id={'integrate-step-' + step}>{title}</h2>
    </div>
    {children}
  </section>
}

export function DeveloperPage({ status, paired, openKeys, openRoutes, openWebhooks }: {
  status: Status; paired: boolean; openKeys: () => void; openRoutes: () => void; openWebhooks: () => void
}) {
  const [lang, setLang] = useState<Language>('curl')
  const [channel, setChannel] = useState<Channel>(
    () => channels.find(item => status.services[item.id])?.id ?? 'sms',
  )
  const origin = window.location.origin
  const isAdmin = status.scope === 'admin'
  const active = channels.find(item => item.id === channel)!
  const readStatus = [
    'curl -sS --fail-with-body --max-time 15 \\',
    '  "$HTTPPHONE_API_BASE_URL/v1/activity/' + channel + '/$JOB_ID" \\',
    '  -H "Authorization: Bearer $HTTPPHONE_API_KEY"',
  ].join('\n')
  return <div className="integrate-page">
    <section className="panel integrate-hero" aria-label="How HTTPPhone works">
      <span className="integrate-pill">Free local testing</span>
      <h2>Test without a phone</h2>
      <p>Your app calls HTTPPhone. The simulator returns test delivery results without contacting a carrier, phone, or WhatsApp account. When you’re ready, choose a live provider on your gateway.</p>
    </section>

    <Step step={1} title="Set up your backend">
      <p className="muted">Create an API key with <strong>Send messages &amp; calls</strong> access. Leave it unbound to a phone for simulator tests. Keep the key on your backend, never in browser code or an APK.</p>
      {isAdmin && <button type="button" className="secondary" onClick={openKeys}><Icon as={icons.key} size={16} />Open API keys</button>}
      {!isAdmin && <p className="muted">Ask a workspace admin for an unbound send key if you don’t have one.</p>}
      <details className="sample-more">
        <summary>Environment setup for Bash or Zsh</summary>
        <p className="muted">The shell prompts for your key without displaying it or saving it in command history. Use a new request ID for a new job and keep the same ID when retrying it.</p>
        <CopyBlock title="Shell environment" code={[
          'export HTTPPHONE_API_BASE_URL=' + JSON.stringify(origin),
          'printf "HTTPPhone API key: "',
          'read -rs HTTPPHONE_API_KEY',
          'echo',
          'export HTTPPHONE_API_KEY',
          'export HTTPPHONE_REQUEST_ID="local-test-001"',
        ].join('\n')} />
      </details>
    </Step>

    <Step step={2} title="Send a simulated request">
      <div className="integrate-choices">
        <fieldset>
          <legend>Channel</legend>
          <div className="integrate-options">
            {channels.map(item => <label key={item.id}>
              <input type="radio" name="integrate-channel" checked={channel === item.id} onChange={() => setChannel(item.id)} />
              <Icon as={pageIcon(item.page)} size={15} />{item.name}
            </label>)}
          </div>
        </fieldset>
        <fieldset>
          <legend>Code example</legend>
          <div className="integrate-options">
            {languages.map(item => <label key={item.id}>
              <input type="radio" name="integrate-language" checked={lang === item.id} onChange={() => setLang(item.id)} />{item.name}
            </label>)}
          </div>
        </fieldset>
      </div>
      {!status.services[channel] && <p className="notice info">This channel is paused in your workspace. Ask an admin to enable it in Settings before running this example here.</p>}
      <CopyBlock key={channel + ':' + lang} title={active.name + ' simulator request'} code={simulatorExample(channel, lang)} />
      <p className="muted integrate-footnote">Run the example from your terminal or backend. HTTP 202 means the job was queued, not delivered.</p>
      <details className="sample-more">
        <summary>Check the job status or use webhooks</summary>
        <p className="muted">Set <code>JOB_ID</code> to the <code>id</code> returned above. The status API shows the current result and its timeline.</p>
        <CopyBlock key={channel} title="Check the selected channel’s job" code={readStatus} />
        <p className="muted">In production, use a signed HTTPS webhook instead of constant polling. Verify the signature against the raw body, reject stale timestamps, and deduplicate by <code>delivery_id</code>.</p>
        {isAdmin && <button type="button" className="secondary" onClick={openWebhooks}>Open Webhooks</button>}
      </details>
    </Step>

    <Step step={3} title="Choose a live provider">
      <p className="muted">Configure live credentials on the gateway server, not in your app. Keep the same HTTPPhone endpoint and replace the simulator provider in your backend request with a matching live provider below. Use your own approved test recipient when trying a live route.</p>
      <dl className="integrate-routes">
        <div><dt>Android handset <span>{paired ? 'Paired here' : 'Setup required'}</span></dt>
          <dd><code>handset</code> · SIM SMS and dial-out calls. Pair an Android phone first.</dd></div>
        {status.providers.bluetooth && <div><dt>SIM + AI (Bluetooth)</dt>
          <dd><code>bluetooth</code> · Place a real call with the configured phone and AI4Calling agent.</dd></div>}
        {status.providers.web && <div><dt>Browser call</dt>
          <dd><code>web</code> · Create a voice call link without a phone carrier.</dd></div>}
        {status.providers.android && <div><dt>Android Local Server</dt>
          <dd><code>android</code> · Send SMS through the configured Android Local Server.</dd></div>}
      </dl>
      {status.providers.bluetooth && <details className="sample-more">
        <summary>Call an approved number from your SIM</summary>
        <p className="muted">Set `HTTPPHONE_TEST_NUMBER` to your approved test number. Use a new request ID for each new call.</p>
        <CopyBlock title="Bluetooth SIM call request" code={[
          'curl -sS --fail-with-body "$HTTPPHONE_API_BASE_URL/v1/calls"',
          '  -H "Authorization: Bearer $HTTPPHONE_API_KEY"',
          '  -H "Idempotency-Key: $HTTPPHONE_REQUEST_ID"',
          '  -H "Content-Type: application/json"',
          String.raw`  --data "{\"provider\":\"bluetooth\",\"recipient\":\"$HTTPPHONE_TEST_NUMBER\"}"`,
        ].join(' ')} />
        {isAdmin && <button type="button" className="secondary" onClick={openWebhooks}>Configure signed webhooks</button>}
      </details>}
      <p className="muted">Self-hosting is free. Your SIM plan applies to handset SMS and calls.</p>
      <div className="row">
        {isAdmin && <button type="button" className="secondary" onClick={openRoutes}>View live integrations</button>}
        <a href="/docs" target="_blank" rel="noopener noreferrer">API reference</a>
      </div>
    </Step>
  </div>
}

