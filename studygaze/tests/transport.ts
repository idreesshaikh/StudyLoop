// Alternate transport for environments that prohibit binding a loopback port.
// The same authentication, clock, event, file and replay tests run in both modes.
import { EventEmitter } from 'node:events'
import { vi } from 'vitest'

vi.doMock('node:net', async importOriginal => ({
  ...await importOriginal<typeof import('node:net')>(),
  createServer: () => ({
    listen: (_: number, __: string, callback: () => void) => callback(),
    address: () => ({ port: 8765 }),
    close: (callback: () => void) => callback()
  })
}))

vi.doMock('ws', () => {
  let server: EventEmitter
  class Server extends EventEmitter {
    constructor() {
      super()
      server = this
      queueMicrotask(() => this.emit('listening'))
    }
    close(callback: () => void): void { callback() }
  }
  class Socket extends EventEmitter {
    static OPEN = 1
    readyState = 1
    peer?: Socket
    constructor(url?: string) {
      super()
      if (url) {
        this.peer = new Socket()
        this.peer.peer = this
        queueMicrotask(() => server.emit('connection', this.peer))
      }
    }
    send(data: string): void { queueMicrotask(() => this.peer?.emit('message', Buffer.from(data))) }
    close(): void {
      if (this.readyState !== 1) return
      this.readyState = 3
      this.emit('close')
      this.peer?.close()
    }
  }
  return { WebSocket: Socket, WebSocketServer: Server }
})
