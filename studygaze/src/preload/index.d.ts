import type { StudyApi } from '@shared/study'

declare global {
  interface Window {
    lab: StudyApi
  }
}

export {}
