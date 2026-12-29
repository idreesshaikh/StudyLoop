# Interface design

Use the existing interface and tokens as the starting point. The researcher
should be able to see what changed, why it matters, and what to do next.

The look is a plain page with the system font, one blue for actions, and soft grey
tiles for what belongs together. Tone and space group things, so tiles have no
outline. Only what floats over the page (menus, popovers, dialogs, tooltips) casts a
shadow. StudyGaze uses the same colours and the same arrangement, so the two read as one
tool.

## Rules for both tools

- **Nothing moves.** Pressing a control never shifts what is around it. A line that can
  appear keeps its space, a button that changes its words keeps its width, and what is new
  replaces what was there or floats over it. A chart's legend and definition go below the
  plot, so the plot always starts in the same place. Measure it in a browser; don't judge it
  by eye.
- **A failure says why beside its button.** The free space next to the button holds the
  sentence (`DialogFooter`'s `error`, `ActionError`). It is never a box pushed in above. A
  problem is said once, and where a protocol field can solve it, it links to that field.
- **A press answers at once.** A selection is local state, not a round trip through the
  address or the server, and a button that waits for anything shows that it is working. Ticks
  in a detail pane save at once; there is no second button to forget. While a dialog fades
  out, the page behind it already takes presses.
- **The same thing looks the same and stands in the same place.** A list is on the left and
  what it opens is on the right, in StudyLoop's Run and in StudyGaze's window. The next step is
  the one filled button, always the rightmost, and its words stay the same while a form is
  filled in. What doesn't apply is greyed in its place, never taken away, and every greyed
  button looks the same.
- **One dialog takes another's place.** When a dialog opens as another closes (Edit details from
  Review protocol), the page behind stays dimmed and nothing fades (`useTakeOver` in `ui/dialog.tsx`).
- **No decoration that looks like information.** No status dots, badges, coloured squares or
  small pictures of a design. A state is a word, and red is only for something wrong.
- **A key has the shape of its mark.** If the mark is a bar, so is its key. On a timeline only
  AI use is a dot, because every other row is bars.
- **Say only what the study has.** Conditions appear where at least two are compared. A pilot,
  an exclusion or a problem is named; the ordinary state is not.
- **Never draw from missing data.** Until the sessions have loaded the page says so; a zero is
  a claim.
- **Cut before adding.** Facts about one thing go in one line, joined by commas
  (`line` in `lib/studySessions.ts`).

A study's sessions come from its schedule (`lib/studySessions.ts`; `src/shared/schedule.ts` in
StudyGaze), so a session that isn't recorded yet has its place too.

## Layout and typography

Text uses the system font (`--font-sans`) and measurements its monospace
companion (`--font-mono`); no font is downloaded. Type roles are defined in
`platform/src/styles/index.css`; colors, spacing, radii, and motion are in
`platform/src/styles/tokens.css`. Use those values rather than adding
component-specific colors or sizes.

Every page has one bar (`.bar` in index.css) on the page's own column, so what leads
the bar, the headline and the content start on one left edge. Studies and Templates
have the product's name there; a study has its own name, its five pages (Protocol,
Literature, Plan, Run, Data) and **Export**. There is one row of pages and no second level,
so every page's title stands at the same height. A place is a word: ink and weight mark the open one, with no box. Nothing
hides behind a menu button on a phone; the rows stack.

Place things by the job they do. The thing a section is for comes first, at the
top left: the conversation in Protocol, the number to recruit in Plan, the study's
progress in Run, the measurements in Data. Where that is one fact, it is the page's
title (`PageHeader`), written as a sentence: "25 of 48 sessions recorded". What shapes it sits in one panel on the right: the
draft, the assumptions. An action sits on the thing it changes, and nothing is
said twice on one screen. StudyGaze follows the same rule: one
stage holds the session from its first field to its validation, so the next step is
always in one place.

Every page is a `Surface`: one scroller and one content width (`--measure-work`), so
moving between pages keeps one left edge, and a page keeps its width while it loads.
Inside it, prose stops at `max-w-reading` and a short form at `max-w-narrow`. The page is plain; what belongs together sits on one
soft grey `.sheet` (16px corners, no outline, no shadow; controls have 8px corners). Don't nest sheets, and don't outline a group that a
sheet or a fill already separates. A result, a note or a short section sits on
the ground under its heading; a sheet is for lists and panes.

Once a conversation starts, Protocol shows the protocol draft beside it, with the
draft's status, **Edit details** and **Review protocol** on the draft itself. Where
the workspace is too narrow for both, a bar above the chat keeps the status and
**Review protocol**. Once the protocol is applied, **Plan recruitment** takes that place.

When all is well, say nothing: a check, a count or a note appears only when there is something
to do about it.

A section stays mounted once it has been opened, so switching away never loses
half-typed work. It gets `active` to know when it is on screen, and refreshes
quietly when it comes back.

In a window under 30rem tall (a phone on its side, or 200% zoom and up) nothing
is pinned: the page scrolls as one (the `short:` variant). On paper a section
prints as one continuous light page without its controls.

Cards that belong to one thought sit side by side at one height, with the answer above
both: Plan and Data share one layout, the chart on the left and a panel on the right. What is on or off is an aligned checklist, not a sentence. A statistic's
method and caveats open from one button named for what they hold ("How this was calculated").

Use one heading per view, clear labels, and a primary action for the next step.
Group comparable items in lists or tables. Keep explanatory copy short and
put detailed assumptions beside the calculation or measure they explain.

The Protocol workspace follows the conversation-first approach of
[Open WebUI](https://docs.openwebui.com/features/chat-conversations/): chat is
the main task, with research tools available when needed. The header, messages,
and compact, growing composer share one reading column. Keep a single visible
Review protocol action; applying a protocol belongs in the review dialog. Do not
hide pending decisions, source quality, or approval requirements to reduce text.

Plan presents a short summary and participant assignment first. Preserve the selected participant when switching tabs and refresh
the plan on return. Initial loading must not briefly show an empty plan or
sample-size panel before the actual plan arrives.

## Color and meaning

The blue accent identifies actions and selection: `--accent` sets text and
icons, `--accent-fill` sits under white text. A view has one filled blue button,
its next step. The choices beside it are `secondary` (grey fill), `plain` (blue
text) or `ghost` (neutral, for icons and toolbars). `danger` is tinted red and
fills only under the pointer.

Grey fills (`--fill`, `--fill-hover`, `--track`) are translucent, so one value
works on every surface. Light and dark themes use separate token values; the
theme is Light until someone chooses Dark or Automatic. "Increase contrast", reduced motion
and forced colors each have their own rules in the stylesheets.

Status, source quality, and errors must remain readable without relying on
color alone. A status is a word, in red only when something is wrong, and nothing
when the row already says it (a condition that allows AI, an undecided session).
A status whose absence would read as a result stays: "No AI-use signal recorded"
is never blank. Blue text is always something you can press.

Measured data has one colour, `--series`, which clears 3:1 on a plate in both themes
(`check-contrast.mjs` asserts it). Conditions are told apart by their place and name, never
by colour, so no chart needs a legend. Where each participant has one value under both
conditions, a thin line joins the two, because the change within a person is what such a study
compares. Marks are flat: no rounded bars or boxes, and a zero
is a short mark on the baseline. Ordinary events are the neutral mark colour, AI use is blue,
and red is an event with a problem. Tooltips use `popup-panel`.

A source score is a number. An absent score reads as unrated; an unsourced proposal
says "No paper cited". Neither should look like a measured result or a validation failure.

## Interaction

Preserve keyboard operation, visible focus, and labelled fields. Errors should
name the failed action and allow recovery. Keep form input when a request fails.
Never report a successful save without a server response.

Every request goes through `lib/http.ts`, so a failure always arrives as a
sentence. Show it with `plainErrorMessage`.
A failed background refresh never removes what is already on screen: say when it
was last updated and offer Try again, in an offline `Notice`. A problem notice is
an `alert` and interrupts; an offline one is a `status` and waits its turn.

Results that are only visible (a copied link, a finished search) are also said,
once, with `announce()`. A button that is working uses `busy`, which keeps the
keyboard focus that `disabled` would drop. When the thing that had focus goes
away, move focus to the nearest heading or neighbour; a dialog that deletes its own
opener names that place with `fallbackFocus`. Move focus in an effect that follows the
update, or after `flushSync` in a request's handler. Never wait for the next frame: on a slow
computer it comes before the update, and the focus is lost.

Facts about one thing are one line joined by commas ("With Copilot, Oct 8 at 3:30 PM, Task B"),
never a chain of middle dots and never a row of chips. A session has the same name and the same
order of facts in a list and over its page, in StudyLoop and StudyGaze; the task comes last, where a
narrow window cuts it.

Run and Literature are the same `shell/SplitView.tsx`: a `shell/ItemList.tsx` on the left that
scrolls inside its pane, and what is chosen from it on the right. Something is always open, up and
down move through the list, and on a phone the two take turns. In Run, what needs a look has a
warning sign. Other lists over 25 rows are paged with `ui/pagination.tsx`, and a search runs over the
whole list, not the page. A session has one decision (Undecided, Include, Exclude or Pilot) in one
place, at the foot of its pane.

Templates lists every design as the same row, under what a researcher wants to compare or
see: its name, what it would show, and how many people it needs. Its details use the rows of
the plan beside the chat and end in the same Use this template action as its row.

A long dialog lists its sections on the left and shows all of them open on the right
(`SectionIndex`): Protocol details and Review protocol share this frame, so moving between them
moves nothing, and nothing in them folds. Consent
must be readable before recording begins.

Dates and times use `lib/dates.ts`, in the reader's own language and time zone;
exports keep UTC. Text a researcher wrote sets its own direction (`dir="auto"`,
or `<bdi>` inside a sentence).

## Words

Study, protocol, draft, condition, measure, analysis plan, participant, link,
session, paper, check. A session is one recording: one task in one condition. A
participant's whole appointment is a visit. A protocol is applied, never recorded or approved. A
condition appears exactly as the researcher wrote it. The main measure is "Time
to first passing test". Link states are Not used yet, Connected, Sending data,
Revoked and Expired. No ids, code names, ISO times or status codes on screen.

## Checks

Run `npm run check` and `npm run a11y` in `platform/`. Behaviour is checked per
screen in `scripts/surfaces/`; `node scripts/surface-regression.mjs --only run`
runs one screen, and `--base` points it at an app that is already running.
`node scripts/ui-regression.mjs` walks the whole app in independent sections that run
side by side (`--only a,b` for some of them, `--audit` to add the WCAG checks at every
size and theme). Check changed views at desktop and mobile widths, including loading,
empty, and error states.

## Form controls

One spec (`.control`, tokens.css/index.css); checked by frontend lint and browser accessibility verification.

- Control: 40px, 1px `--control-edge` border, input radius, field fill, no
  shadow, on Input, Textarea, Select and the input group. Disabled is the well;
  read-only is the well with a normal edge; invalid is a critical edge plus icon
  and text, never colour alone.
- Focus: one 2px accent ring over the border, identical everywhere (a group
  draws it on its wrapper); forced-colors maps it to Highlight.
- Numbers: native spinners hidden; `stepper` only where +/- helps; arrow keys
  always work. A unit is muted text inside the field edge (`unit="min"`).
- Checkbox: always `ui/checkbox.tsx`, never raw `type="checkbox"`: empty box
  off, accent fill and check on, dash for indeterminate; the row is the 24px hit area.
- Field (`ui/field.tsx`): label at control size, 6px gap, hint or error below,
  20px between fields; wires id, aria-describedby, aria-invalid. Placeholders
  are short examples; guidance goes in the hint. `autoGrow` textareas have no grip.
- Popups and segmented controls: use the wrappers in `ui/`. Dialogs, menus and
  selects use ui-sdk; segmented controls use the shared radio-group wrapper. A one-off
  popup (the citation card, the capture toggle) uses ui-sdk parts directly with
  the shared `popup-panel` class. A select is a listbox (options, typeahead),
  not a menu. Menus, selects, popovers and dialogs fade and
  grow slightly; on phones a dialog rises as a sheet. Reduced motion removes both.
- Dialog: `DialogHeader`, one scrolling `DialogBody`, sticky `DialogFooter`
  (secondary left of primary), capped in dvh, a hairline only where content is
  hidden beyond the edge, a bottom sheet on phones. Give a form's first field
  `initialFocus`. Footer submit uses `form="id"`. Validation: role=alert
  summary of links that focus fields, plus inline errors.
- A default button is as tall as a field (40px), so the two line up in a row;
  a segmented control beside a field is 40px too. `sm` is for dense rows and
  card footers. Touch screens get 44px targets. A disabled primary turns grey,
  so a grey button never reads as the next step; other kinds fade.
- A text button carries no icon that repeats its words. Icons stand alone, with
  a label, or say what words don't (an external link, a row's chevron). Hover
  fills on list rows follow the pointer at once, with no fade.
- A filter over a list is a `SearchField`, inside or directly above its list.
- Detail opens beside its row or in a dialog. Only a message in the chat may open
  in place, with a native `<details>`, because the text under it is already read.
- A note (`Notice`, kind note) is a grey icon and text on the ground, with no
  box; only problems and lost connections get a fill. A search field's label is
  its placeholder.
- An empty state names what will appear and offers the action that starts it
  (`EmptyState`: title, one line, action; no pictogram). No dashed boxes.
- A failure that can be retried is a `Notice` with `onRetry`, which adds **Try again**.
  What is on its way is a `Loading` line; it waits a moment, so a quick answer never flashes it.
- A page that needs a protocol first is `NoProtocol`: one title, what a protocol makes
  possible here, **Open Protocol**.
- A link in a sentence has the class `link`, whether it is an anchor or a button.
- Numbers in a table are right-aligned, with the unit once, in the heading.
- A line that comes and goes under a field (a lookup's progress or result)
  keeps its space reserved, so nothing below it moves.
