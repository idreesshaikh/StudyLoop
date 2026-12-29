import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, expect, it } from 'vitest'
import { byteRange, videoResponse } from '../src/main/media'

let folder = '', video = ''
beforeAll(async () => {
  folder = await mkdtemp(join(tmpdir(), 'media-'))
  video = join(folder, 'screen.mov')
  await writeFile(video, '0123456789')
})
afterAll(() => rm(folder, { recursive: true }))

it('serves the part of a video the player asks for, so it can move to any moment', async () => {
  const middle = await videoResponse(video, 'bytes=4-6')
  expect([middle.status, middle.headers.get('content-range'), middle.headers.get('content-length'), await middle.text()])
    .toEqual([206, 'bytes 4-6/10', '3', '456'])
  expect(await (await videoResponse(video, 'bytes=7-')).text()).toBe('789')
  expect(await (await videoResponse(video, 'bytes=-2')).text()).toBe('89')
  const whole = await videoResponse(video, null)
  expect([whole.status, whole.headers.get('accept-ranges'), await whole.text()]).toEqual([200, 'bytes', '0123456789'])
})

it('refuses a part that is not there and never reads past the end', async () => {
  expect((await videoResponse(video, 'bytes=10-')).status).toBe(416)
  expect(byteRange('bytes=8-900', 10)).toEqual({ start: 8, end: 9, partial: true })
  expect(byteRange('bytes=-', 10)).toEqual({ start: 0, end: 9, partial: false })
  expect(byteRange('bytes=0-', 0)).toBeNull()
})
