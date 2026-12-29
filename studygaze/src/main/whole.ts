import { randomUUID } from 'node:crypto'
import { promises as fs } from 'node:fs'

/** Writes the file whole or not at all: a crash can’t leave half of it. */
export async function writeWhole(file: string, text: string): Promise<void> {
  const temporary = `${file}.${randomUUID()}.tmp`
  try {
    await fs.writeFile(temporary, text, { mode: 0o600, flag: 'wx' })
    await fs.rename(temporary, file)
  } finally {
    await fs.rm(temporary, { force: true })
  }
}
