import type { MenuItemConstructorOptions } from 'electron'
import type { MenuCommand } from '@shared/study'
import { SHOW_IN_FILES } from '@shared/system'

export interface MenuState {
  /** The studies on this Mac, the last opened first. */
  studies: { folder: string; name: string }[]
  open: string | null
  /** Whether StudyLoop on this computer handed the open one over. */
  linked: boolean
}

type Send = (command: MenuCommand, folder?: string) => void

/** Every study on this Mac, the open one ticked. */
export const studyList = ({ studies, open }: MenuState, send: Send): MenuItemConstructorOptions[] =>
  studies.map(({ folder, name }) => ({ label: name, type: 'radio', checked: folder === open, click: () => { if (folder !== open) send('open-study', folder) } }))

/** What can be done with studies: the same items in the File menu and under the study's name. */
export function studyActions({ open, linked }: MenuState, send: Send): MenuItemConstructorOptions[] {
  const item = (label: string, command: MenuCommand, extra: MenuItemConstructorOptions = {}): MenuItemConstructorOptions =>
    ({ label, click: () => send(command), ...extra })
  const own = { enabled: open !== null }
  return [
    item('New Study…', 'new-study', { accelerator: 'Shift+CmdOrCtrl+N' }),
    item('New Study from StudyLoop…', 'new-study-from-protocol'),
    item('Open Study…', 'open-study', { accelerator: 'CmdOrCtrl+O' }),
    { type: 'separator' },
    item('Rename Study', 'rename-study', own),
    item('Study Setup', 'setup', own),
    item('Import from StudyLoop…', 'import-protocol', own),
    item('Import Trials…', 'import-trials', own),
    item('Import Results…', 'import-results', own),
    item(SHOW_IN_FILES.replace('Show', 'Show Study'), 'show-study', own),
    { type: 'separator' },
    item('Export Study…', 'export-study', own),
    item('Export AI Prompts…', 'export-prompts', own),
    item(linked ? 'Send to StudyLoop' : 'Export for StudyLoop…', 'export-for-studyloop', own),
    { type: 'separator' },
    item('Remove Study from List…', 'remove-study', own)
  ]
}
