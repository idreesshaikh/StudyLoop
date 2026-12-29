<p align="center">
  <img src="icons/icon.svg" alt="" width="96" height="96">
</p>

<h1 align="center">StudyBrowser</h1>

StudyBrowser is a Chrome extension that records what a participant does in the browser during a StudyGaze session:
the tabs on the study's allowed domains, each prompt and each finished answer on ChatGPT, Claude and a study's own prototype, and
where the parts of the chat or of any other page are on the screen. It sends its events only to StudyGaze on the same computer (port 8765, with a
token), which writes them into the session folder under `browser/`.

## Install

1. In StudyGaze, choose **StudyGaze → Settings → StudyBrowser → Extension → Open**.
2. In Chrome, open `chrome://extensions`, turn on **Developer mode**, choose **Load unpacked** and select that folder.
3. In StudyBrowser's options, paste the **Token** from the same settings and keep port 8765.

Load it in one Chrome profile only, and grant site access only after the participant has consented.
[Running a study](../docs/running-a-study.md), steps 5 and 8, gives the full setup and the checks before a session.

## Build

```sh
npm install
npm run typecheck
npm run build
```

`build.mjs` writes `background.js`, `options.js` and the files in `vendor/`.

## Licence

MIT. StudyBrowser is built from Browser Bridge by Vitaly Simonovich, whose notice `LICENSE` keeps.
`THIRD-PARTY-NOTICES.md` lists the bundled components and their licences.
