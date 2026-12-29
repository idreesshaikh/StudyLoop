// The recorder contract: Study Event lines and recorder.json. The schemas in contract/ are copies of the ones
// StudyLoop publishes (protocol/src/protocol/schema), checked by StudyTrace too; tests keep the copies equal.
import eventSchema from './contract/study-event.schema.json'
import recorderSchema from './contract/recorder.schema.json'

type Schema = Record<string, unknown>

export const SCHEMAS: Record<'study-event' | 'recorder', Schema> = {
  'study-event': eventSchema as Schema,
  recorder: recorderSchema as Schema
}

type ContentPolicy = 'metadata-only' | 'redacted' | 'full'

export interface RecorderManifest {
  contract: 1
  recorder: string
  title: string
  version: string
  captures: string[]
  content: ContentPolicy
  events?: string[]
  files?: Record<string, string>
}

const TYPES: Record<string, string> = {
  object: 'an object', array: 'a list', string: 'text', integer: 'a whole number', number: 'a number', boolean: 'true or false'
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function is(value: unknown, kind: string): boolean {
  if (kind === 'integer') return Number.isInteger(value)
  if (kind === 'number') return typeof value === 'number' && Number.isFinite(value)
  if (kind === 'object') return isObject(value)
  if (kind === 'array') return Array.isArray(value)
  return typeof value === kind
}

/** Check a value against the part of JSON Schema the contract uses (StudyLoop's tests pin that part). */
export function contractErrors(value: unknown, schema: Schema, at = 'value'): string[] {
  const kind = schema.type as string | undefined
  if (kind && !is(value, kind)) return [`${at} must be ${TYPES[kind]}`]
  const found: string[] = []
  if ('const' in schema && value !== schema.const) found.push(`${at} must be ${JSON.stringify(schema.const)}`)
  if (Array.isArray(schema.enum) && !schema.enum.includes(value)) found.push(`${at} must be one of ${schema.enum.join(', ')}`)
  if (typeof value === 'string') {
    const length = [...value].length
    if (length < Number(schema.minLength ?? 0) || length > Number(schema.maxLength ?? Infinity)) found.push(`${at} has the wrong length`)
    else if (typeof schema.pattern === 'string' && !new RegExp(schema.pattern, 'u').test(value)) found.push(`${at} has the wrong form`)
  }
  if (typeof value === 'number' && (value < Number(schema.minimum ?? -Infinity) || value > Number(schema.maximum ?? Infinity))) {
    found.push(`${at} is out of range`)
  }
  if (Array.isArray(value)) {
    if (value.length < Number(schema.minItems ?? 0) || value.length > Number(schema.maxItems ?? Infinity)) found.push(`${at} has the wrong number of items`)
    value.forEach((item, index) => found.push(...contractErrors(item, (schema.items ?? {}) as Schema, `${at}[${index}]`)))
  }
  if (isObject(value)) {
    for (const key of (schema.required ?? []) as string[]) if (!Object.hasOwn(value, key)) found.push(`${at} needs ${key}`)
    if (Object.keys(value).length > Number(schema.maxProperties ?? Infinity)) found.push(`${at} has too many entries`)
    const properties = (schema.properties ?? {}) as Record<string, Schema>
    const extra = schema.additionalProperties ?? true
    for (const [key, item] of Object.entries(value)) {
      found.push(...contractErrors(key, (schema.propertyNames ?? {}) as Schema, `${at} key '${key}'`))
      if (Object.hasOwn(properties, key)) found.push(...contractErrors(item, properties[key], `${at}.${key}`))
      else if (extra === false) found.push(`${at} has an unknown field ${key}`)
      else if (isObject(extra)) found.push(...contractErrors(item, extra, `${at}.${key}`))
    }
  }
  return found
}

/** The manifest, or the reason it is not one. */
export function readManifest(value: unknown): { manifest: RecorderManifest } | { problem: string } {
  const problems = contractErrors(value, SCHEMAS.recorder, 'recorder.json')
  return problems.length ? { problem: problems.slice(0, 3).join('; ') } : { manifest: value as RecorderManifest }
}

/** Folders that predate the contract and keep their names, and names StudyTrace and StudyLoop use for streams. */
export const BUILT_IN_FOLDERS = ['browser', 'agent', 'vscode'] as const
const RESERVED_NAMES = new Set<string>([
  ...BUILT_IN_FOLDERS, 'studycode', 'event', 'foreground', 'ide', 'gaze', 'derived', 'metrics', 'logs', 'raw', 'studyagent', 'studybrowser'
])
/** A name no recorder may take: kept in step with StudyTrace's recorders.reserved(). */
export function reservedName(name: string): boolean {
  return RESERVED_NAMES.has(name) || name.startsWith('studytrace')
}
/** Folders StudyTrace writes itself, each with its own recorder.json. A recorder joining StudyGaze cannot take them. */
export const STUDYTRACE_FOLDERS = ['activitywatch'] as const
