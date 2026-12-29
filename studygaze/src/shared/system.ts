/** A Mac, else Linux. */
export const MAC = navigator.platform.startsWith('Mac')
export const SHOW_IN_FILES = `Show in ${MAC ? 'Finder' : 'Files'}`
