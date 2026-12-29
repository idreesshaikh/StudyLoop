import { contextBridge, ipcRenderer } from 'electron'
import type { StudyApi } from '@shared/study'

/* eslint-disable @typescript-eslint/no-explicit-any -- StudyApi types both ends. */
const call = (name: string) => (...args: any[]): Promise<any> => ipcRenderer.invoke(`study:${name}`, ...args)
const on = (channel: string) => (callback: (...args: any[]) => void): (() => void) => {
  const listener = (_event: Electron.IpcRendererEvent, ...args: any[]): void => callback(...args)
  ipcRenderer.on(channel, listener)
  return () => ipcRenderer.removeListener(channel, listener)
}

const lab: StudyApi = {
  openStudy: call('open-study'),
  openExample: call('open-example'),
  newStudy: call('new-study'),
  renameStudy: call('rename-study'),
  removeStudy: call('remove-study'),
  showStudy: call('show-study'),
  studyMenu: call('study-menu'),
  saveSetup: call('save-setup'),
  importSchedule: call('import-schedule'),
  addPictures: call('add-pictures'),
  showPictures: call('show-pictures'),
  pictures: call('pictures'),
  pictureShown: call('picture-shown'),
  pictureRated: call('picture-rated'),
  pictureAreas: call('picture-areas'),
  pictureResults: call('picture-results'),
  pageResults: call('page-results'),
  detectFixations: call('detect-fixations'),
  importProtocol: call('import-protocol'),
  receiveStudy: call('receive-study'),
  snapshot: call('snapshot'),
  displays: call('displays'),
  tracker: call('tracker'),
  health: call('health'),
  overview: call('overview'),
  areas: call('areas'),
  copyAreas: call('copy-areas'),
  savePicture: call('save-picture'),
  run: call('run'),
  answer: call('answer'),
  cancel: call('cancel'),
  answerQuestionnaire: call('answer-questionnaire'),
  cover: call('cover'),
  enterResults: call('enter-results'),
  showSession: call('show-session'),
  trashSession: call('trash-session'),
  exclude: call('exclude'),
  exportStudy: call('export-study'),
  exportPrompts: call('export-prompts'),
  importResults: call('import-results'),
  importTrials: call('import-trials'),
  exportForStudyLoop: call('export-for-studyloop'),
  chooseAgentFolder: call('choose-agent-folder'),
  openSettings: call('open-settings'),
  openConfig: call('open-config'),
  setExtensions: call('set-extensions'),
  copyBrowserToken: call('copy-browser-token'),
  openBrowserExtension: call('open-browser-extension'),
  onActivity: on('study:activity'),
  onBrowserStatus: on('study:browser-status'),
  onDisplayChange: on('study:display-changed'),
  onCommand: (callback) => {
    const stop = on('study:command')(callback)
    ipcRenderer.send('study:listening')
    return stop
  }
}

contextBridge.exposeInMainWorld('lab', lab)
