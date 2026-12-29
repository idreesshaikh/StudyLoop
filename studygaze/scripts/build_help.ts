// The guide as web pages in help/, which the app carries and Help → StudyGaze Help opens. A link to nothing stops the build.
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import { Marked } from 'marked'

const root = resolve(import.meta.dirname, '..')
const PAGES: Record<string, string> = {
  'first-session.md': 'Your first session', 'running-a-study.md': 'Running a study', 'gaze-quality.md': 'Gaze quality', 'study-design.md': 'Study design',
  'research-checks.md': 'What each measurement means', 'session-files.md': 'Files in a session', 'analysis.md': 'Analysis and exports',
  'agents.md': 'Coding agents', 'recorders.md': 'Other recorders', 'quickstart.md': 'In the terminal'
}
const RECORDER = ['session-files.md', 'analysis.md', 'recorders.md']
const source = (name: string): string => join(root, name === 'agents.md' ? 'plugins/agents/README.md' : `${RECORDER.includes(name) ? '../studytrace/' : ''}docs/${name}`)
// As GitHub names a heading, so one link works in both places.
const slug = (text: string): string => text.toLowerCase().replace(/<[^>]+>|&\w+;/g, '').replace(/[^\p{L}\p{N}\s-]/gu, '').trim().replace(/\s/g, '-')

const STYLE = `:root{color-scheme:light}*{box-sizing:border-box}
body{display:grid;grid-template-columns:240px minmax(0,720px);gap:56px;margin:0;font:15px/24px -apple-system,system-ui,sans-serif;color:#1d1d1f;background:#fff}
nav{position:sticky;top:0;align-self:start;min-height:100vh;max-height:100vh;overflow:auto;padding:40px 12px;background:#f5f5f7;font-size:13px;line-height:20px}
nav a{display:block;padding:4px 12px;border-radius:6px;color:inherit;text-decoration:none}nav a:hover{background:#e8e8ed}nav a[aria-current]{background:#e0e0e4;font-weight:600}nav a+div a{padding-left:24px;color:#6e6e73}
main{padding:40px 24px 96px 0}img{display:block;width:100%;border:1px solid #e0e0e4;border-radius:12px}h1{margin:0 0 16px;font-size:32px;line-height:40px;letter-spacing:-.01em}h2{margin:48px 0 8px;font-size:21px;line-height:28px}
p,ul,ol,pre,table{margin:0 0 16px}ul,ol{padding-left:24px}li{margin-bottom:8px}a{color:#0066cc}
code{font:12px Menlo,monospace;overflow-wrap:anywhere}pre{padding:16px;overflow:auto;border-radius:12px;background:#f5f5f7}pre code{overflow-wrap:normal}td code{overflow-wrap:break-word}
table{width:100%;border-collapse:collapse;font-size:13px;line-height:20px}th,td{padding:8px 16px 8px 0;border-bottom:1px solid #e0e0e4;text-align:left;vertical-align:top}
@media(max-width:860px){body{display:block}nav{position:static;min-height:0;max-height:none}main{padding:24px}}
@media print{body{display:block}nav{display:none}}`

export function buildHelp(out: string): void {
  const made = Object.keys(PAGES).map((name) => {
    const headings: { id: string; html: string; depth: number }[] = [], links: [string, string][] = [], pictures: string[] = []
    const marked = new Marked({ renderer: {
      heading({ tokens, depth }) {
        const html = this.parser.parseInline(tokens), id = slug(html)
        headings.push({ id, html, depth })
        return `<h${depth} id="${id}">${html}</h${depth}>\n`
      },
      // StudyTrace’s pages are in a folder of their own, so the guide names them in text: “StudyTrace’s `docs/analysis.md`”.
      codespan({ text }) {
        const to = /^docs\/(.+\.md)$/.exec(text)?.[1]
        if (!to) return `<code>${text.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</code>`
        links.push([to, ''])
        return `<a href="${to.replace(/\.md$/, '.html')}">${PAGES[to]}</a>`
      },
      image({ href, text }) {
        pictures.push(href)
        return `<img src="${href}" alt="${text}">`
      },
      link({ href, tokens }) {
        const text = this.parser.parseInline(tokens)
        if (/^https?:/.test(href)) return `<a href="${href}">${text}</a>`
        const [path = '', id = ''] = href.split('#'), to = path.endsWith('agents/README.md') ? 'agents.md' : path ? basename(path) : name
        links.push([to, id])
        return `<a href="${to.replace(/\.md$/, '.html')}${id && `#${id}`}">${text}</a>`
      }
    } })
    return { name, headings, links, pictures, html: marked.parse(readFileSync(source(name), 'utf8'), { async: false }) }
  })
  for (const { name, links } of made) for (const [to, id] of links) {
    const page = made.find((item) => item.name === to)
    if (!page || (id && !page.headings.some((heading) => heading.id === id))) throw new Error(`${name} links to ${to}${id && `#${id}`}, which the guide doesn’t have`)
  }
  rmSync(out, { recursive: true, force: true })
  mkdirSync(out, { recursive: true })
  for (const { name, headings, html, pictures } of made) {
    for (const picture of pictures) cpSync(join(dirname(source(name)), picture), join(out, picture))
    const contents = headings.filter(({ depth }) => depth === 2).map(({ id, html: text }) => `<a href="#${id}">${text}</a>`).join('')
    const nav = Object.entries(PAGES).map(([file, title]) => file === name ? `<a href="#" aria-current="page">${title}</a><div>${contents}</div>` : `<a href="${file.replace(/\.md$/, '.html')}">${title}</a>`).join('\n')
    writeFileSync(join(out, name.replace(/\.md$/, '.html')),
      `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>${PAGES[name]} – StudyGaze Help</title><style>${STYLE}</style>\n<nav aria-label="Guide">${nav}</nav><main>${html}</main></html>\n`)
  }
}

if (process.argv[1] === import.meta.filename) buildHelp(join(root, 'help'))
