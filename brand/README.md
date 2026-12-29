# The study framework's marks

Every tool of the framework has one mark, built the same way, so the tools read
as one family in a dock, a browser's toolbar, VS Code or a README.

| Tool | Mark | Glyph | Accent |
| --- | --- | --- | --- |
| StudyLoop | ![](studyloop.svg) | an open loop with a point running on it | blue `#0A84FF` |
| StudyGaze | ![](studygaze.svg) | an eye | mint `#63E6E2` |
| StudyTrace | ![](studytrace.svg) | a trace line | orange `#FF9F0A` |
| StudyCode | ![](studycode.svg) | code brackets with a caret | purple `#BF5AF2` |
| StudyBrowser | ![](studybrowser.svg) | a browser window recording | red `#FF453A` |
| StudyAgent | ![](studyagent.svg) | a terminal prompt | green `#30D158` |

## The rules

- **One tile.** A rounded square, 32 units with a corner radius of 7.2 (22.5% of its
  side, close to the corners of macOS app icons), shaded from `#2e2e31` at the top to
  `#18181a`. Small icons add a white hairline at 12% so the tile stays visible
  on dark tab bars and docks; the macOS icon has a shadow instead.
- **One line style.** The glyph is drawn in `#f5f5f7` with lines 2.25 units
  wide, round ends and round joins, inside the square from 5.5 to 26.5.
- **One accent.** Exactly one element of each mark, a dot or a line, takes the
  tool's colour. The colours are Apple's system colours for dark mode: against
  the tile's lightest shade each has a contrast of at least 3.7:1 (StudyLoop's
  blue; the glyph's white 12.4:1), above the 3:1 WCAG 2.2 asks of graphics.
- **The glyph alone** (`*-glyph.svg`) draws its lines in the text colour, for
  headers and documentation; the web app draws StudyLoop's in its `--ink` and
  `--accent` tokens. VS Code's activity bar needs one colour, so StudyCode's
  glyph there is `currentColor` throughout.

## A mark for a new tool or plugin

Draw one glyph on the 32-unit grid with the line style above, choose one
element for the accent, and take a system colour no other tool uses (indigo
`#5E5CE6`, pink `#FF375F`, yellow `#FFD60A`, cyan `#64D2FF` or brown
`#AC8E68`). Add the glyph to `GLYPH` and the colour to `ACCENT` in `marks.py`.
Check it at 16 pixels: if it does not read there, simplify it.

## Building the files

`marks.py` writes every variant of every mark as SVG: the icon on its tile,
the glyph alone, the one-colour glyph and the macOS icon on Apple's 1024 grid.
`png.mjs` renders an SVG at a size with the headless Chromium that StudyLoop's
web app already installs for its checks:

```sh
python3 brand/marks.py /tmp/marks
node brand/png.mjs "$PWD/platform/node_modules/playwright-core/index.mjs" \
  /tmp/marks/studygaze-macos.svg 1024 /tmp/marks/studygaze-1024.png
```

macOS builds `.icns` from an `.iconset` folder of PNGs with `iconutil -c icns`,
and Pillow writes a multi-size `favicon.ico`. Where each tool keeps its files:

| Tool | Files |
| --- | --- |
| StudyLoop | `platform/public/favicon.svg` and `favicon.ico`, `docs/assets/favicon.svg`, `docs/overrides/.icons/studyloop/mark.svg`, `docs/assets/social.png` (shown with shared links), `platform/src/components/brand/StudyLoopMark.tsx` |
| StudyCode | `extension/media/icon.svg` and `icon.png` (256 px), `extension/media/studycode.svg` (activity bar) |
| StudyGaze | `studygaze/assets/icon.svg`, `studygaze/build/icon.icns` |
| StudyBrowser | `studygaze/browser-extension/icons/icon.svg` and `icon16.png` to `icon128.png` (128 px on the macOS grid, as Chrome asks for padding) |
| StudyTrace, StudyAgent | `studytrace/assets/icon.svg`, `studyagent/assets/icon.svg`; the JetBrains plug-in takes StudyTrace’s when it is built |
