import { createReadStream, promises as fs } from 'node:fs'
import { Readable } from 'node:stream'

/** The bytes a Range header asks for, or null when it can't be served. A header this doesn't understand asks for all. */
export function byteRange(header: string | null, size: number): { start: number; end: number; partial: boolean } | null {
  const match = /^bytes=(\d*)-(\d*)$/.exec(header?.trim() ?? '')
  if (!match || (!match[1] && !match[2])) return size > 0 ? { start: 0, end: size - 1, partial: false } : null
  const start = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]))
  const end = match[1] && match[2] ? Math.min(Number(match[2]), size - 1) : size - 1
  return start <= end && start < size ? { start, end, partial: true } : null
}

/**
 * A session's video, in the parts the player asks for. Without parts the player can only read a recording from its
 * start, so moving to a later moment would send it back to 0:00.
 */
export async function videoResponse(path: string, range: string | null): Promise<Response> {
  const { size } = await fs.stat(path)
  const part = byteRange(range, size)
  if (!part) return new Response(null, { status: 416, headers: { 'content-range': `bytes */${size}` } })
  const { start, end, partial } = part
  // StudyTrace's .mov holds H.264, which the player reads as MP4.
  return new Response(Readable.toWeb(createReadStream(path, { start, end })) as ReadableStream, {
    status: partial ? 206 : 200,
    headers: {
      'content-type': 'video/mp4', 'accept-ranges': 'bytes',
      // Only the app's own pages know this address; without the header a frame can't be saved as a picture.
      'access-control-allow-origin': '*', 'content-length': String(end - start + 1),
      ...(partial && { 'content-range': `bytes ${start}-${end}/${size}` })
    }
  })
}
