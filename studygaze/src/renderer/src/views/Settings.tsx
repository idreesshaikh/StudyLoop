import { useEffect, useState } from 'react'
import { EXTENSIONS } from '@shared/protocol'
import type { StudyCommand } from '@shared/study'
import { Activity } from '../components/Activity'
import { KEEPS, RECORD, RECORDERS } from '../components/Recorders'
import { Button, Group, Row, Switch } from '../components/UI'
import { nextDraft, readiness } from '../lib/draft'
import { useLab } from '../lib/lab'

/** This computer, whatever the study: the Settings window. */
export function Settings(): React.JSX.Element {
  const { snapshot, activity, message, busy, act, tell, dismiss } = useLab()
  const [copied, setCopied] = useState(false)
  useEffect(() => { document.title = 'Settings' }, [])
  if (!snapshot) return <main className="settings" />
  const { browser, eyeTracking, extensions } = snapshot
  const run = (command: StudyCommand): void => void act(() => {
    const { input } = readiness(snapshot, nextDraft(snapshot), { display: undefined, tracker: null })
    return window.lab.run(command, { ...input, ...(!eyeTracking && { gaze: 'none' as const }) })
  })

  return (
    <main className="settings">
      <h1 className="sr-only">Settings</h1>
      <Group title="This computer">
        <Row label="Eye tracking" detail={eyeTracking ? 'Software for Tobii trackers' : '270 MB from PyPI, under Tobii’s and PsychoPy’s licences'}>
          {eyeTracking ? 'Installed' : <Button disabled={busy} onClick={() => run('add-eye-tracking')}>Add</Button>}</Row>
        <Row label="Ready to record" detail={eyeTracking ? 'Disk, screen access, display and eye tracker' : 'Disk, screen access and display'}>
          <Button disabled={busy} onClick={() => run('preflight')}>Check</Button></Row>
        <Row label="Display corners" detail="A red square in each"><Button disabled={busy} onClick={() => run('smoke')}>Test</Button></Row>
        <Row label="Limits and video" detail="In config.toml, for this computer">
          <Button aria-label="Open config.toml" onClick={() => tell(window.lab.openConfig)}>Open</Button></Row>
      </Group>
      <Group title="Extensions" detail="Offered in each study’s Setup">
        {EXTENSIONS.map((name) => <Row key={name} label={RECORDERS[name]} detail={RECORD[name]} control>
          <Switch checked={extensions.includes(name)} onChange={(on) => void act(() => window.lab.setExtensions(on ? [...extensions, name] : extensions.filter((other) => other !== name)))} /></Row>)}
        {browser.recorders.map((item) => <Row key={item.recorder} label={item.title} detail={KEEPS[item.content]}>Connected</Row>)}
      </Group>
      {extensions.includes('browser') && <Group title="StudyBrowser">
        <Row label="Extension" wrong={Boolean(browser.error) || (browser.connected && (browser.outdated || !browser.siteAccess))}
          detail={browser.error ?? (!browser.connected ? 'Not connected. Load its folder in chrome://extensions.'
            : browser.outdated ? `Version ${browser.extensionVersion} is old. Reload it in chrome://extensions.` : browser.siteAccess ? `Connected, version ${browser.extensionVersion}` : 'Connected. Give it site access in its options.')}>
          <Button aria-label="Open the extension’s folder" onClick={() => tell(window.lab.openBrowserExtension)}>Open</Button></Row>
        <Row label="Token" detail={`For the extension’s options, port ${browser.port}`}>
          <Button aria-label="Copy the token" disabled={!browser.token} onClick={() => tell(async () => {
            await window.lab.copyBrowserToken()
            setCopied(true)
            window.setTimeout(() => setCopied(false), 1600)
          })}>{copied ? 'Copied' : 'Copy'}</Button></Row>
      </Group>}
      <Activity activity={activity && ['add-eye-tracking', 'preflight', 'smoke'].includes(activity.command) ? activity : null} message={message}
        onDismiss={dismiss} tell={tell} />
    </main>
  )
}
