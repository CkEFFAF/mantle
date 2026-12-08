# Plugin UX

At this stage, build Experiments deep, Papers to a usable reader, Office
as agent tools with no panel of its own, and Life as a single calendar
card. Experiments and Papers are where the daily research work happens,
and together they prove the plugin contract end to end. Office and Life
depend on capabilities that do not exist yet (office automation and a
phone client), so heavy UI there would be built on sand.

Every plugin follows the same small anatomy, so the user learns one
interaction model and each plugin costs less to build.

## Shared patterns

### Plugin anatomy

A plugin ships at most five UI pieces. Anything else is a sign the
plugin is becoming a separate app.

| Piece         | What it is                                                 | Example (Experiments)                               | Required |
|---------------|------------------------------------------------------------|-----------------------------------------------------|----------|
| Primary view  | The panel that opens in the project workspace              | Experiment board grouped by hypothesis              | Yes      |
| Detail view   | One record with its links, history and actions             | Experiment detail: config diff, curves, runs, notes | Yes      |
| Record card   | Small inline card in chat, search results and other panels | "edge-pool-v2 · succeeded · best val/R@50"          | Yes      |
| Compact view  | Phone and Home "Today" card                                | Running and finished experiments today              | Optional |
| Custom editor | Only where generic forms fail                              | Curve overlay, PDF reader                           | Optional |

### Generic views first

The shell renders a list, table, form and detail page for any record
type from its JSON Schema. A plugin only builds custom views where the
generic one is clearly worse (curves, a PDF page, a calendar). Version
0.1 of every plugin should run on generic views plus one custom view.

### Three modes: look, ask, act

| Mode | What happens                                                                 | Model call | UI rule                                                                                                 |
|------|------------------------------------------------------------------------------|------------|---------------------------------------------------------------------------------------------------------|
| Look | Browse, filter, compare, plot                                                | None       | Instant; everything comes from records                                                                  |
| Ask  | Select items, then "Ask the agent"; the selection is pinned into the session | Yes        | Opens the agent pane beside the view, never a new page                                                  |
| Act  | Launch, write, send, schedule                                                | Sometimes  | Always shows what will happen and where (device, scope), with a confirmation when the grant requires it |

The split matters for cost: looking at your own data should never spend
tokens.

### Agent hand-off, both directions

- **View to agent:** every selection has "Ask about this"; the agent
  receives record ids, not screenshots or pasted text.

- **Agent to view:** when the agent creates or mentions a record, it
  appears as a record card; clicking it opens the owning panel focused
  on that record (ui.focus).

- **Proposals, not silent writes:** when the agent wants to create
  several records (an ablation set, notes from a paper), the view shows
  them as a draft list the user accepts in one click.

### Consistency rules

- One status vocabulary and colour set across plugins: planned, queued,
  running, done, failed, archived.

- One confirmation dialog for every act that touches a device or leaves
  the system.

- Every visible item shows its scope and has a copyable id; every
  derived item links to its source.

- Every plugin contributes to the project's activity feed and to Home
  "Today"; none keeps its own notification system.

## Staging

Depth follows two tests: does the user do this work every week, and does
the system already have the capability it needs? Experiments and Papers
pass both; Office passes the first but lacks reliable office automation;
Life fails the second until a phone client and its safety layer exist.

<img src="plugin-ux-media/media/image1.png"
style="width:6in;height:3.25in"
alt="plugin staging · 4 plugins × 3 stages" />

plugin staging · 4 plugins × 3 stages

Each stage ends with a usable plugin, not a partial one: version 0.1 of
Office is useful as agent tools even with no panel, and version 0.1 of
Life is useful as a read-only day view.

## Experiments

The Experiments view answers three questions without a model call: what
am I testing, what is running, and what worked. It organises experiments
under the hypotheses they test, because a flat list of runs loses the
reason each run exists.

<img src="plugin-ux-media/media/image2.png"
style="width:6in;height:3.53571in"
alt="Experiments primary view · mock-up" />

Experiments primary view · mock-up

The mock-up shows the board tab. Selecting a card fills the detail pane;
selecting two or more enables Compare and "Ask about selection".

### Screens

| Screen          | Purpose                                   | Key elements                                                                                                   | Version            |
|-----------------|-------------------------------------------|----------------------------------------------------------------------------------------------------------------|--------------------|
| Board           | See the state of the research at a glance | Hypothesis groups, experiment cards with status and best metric, drag a card to another hypothesis             | 0.1                |
| Table           | Scan and sort many experiments            | Generic record table with metric columns, config columns on demand, saved filters                              | 0.1 (generic view) |
| Detail          | Understand one experiment                 | Live curves, config diff against baseline, runs and logs, linked notes and memory items, actions               | 0.1                |
| Compare         | Decide what worked                        | 2 to 6 experiments: metric table with deltas, overlaid curves, config diff matrix                              | 0.1                |
| Launch dialog   | Start a run safely                        | Command, working directory, target device with free GPU memory and queue, estimated duration if known, confirm | 0.1                |
| Sweep builder   | Plan a grid or ablation                   | Factors and values, preview of the generated experiments, launch as a batch with a concurrency limit           | 0.2                |
| Hypothesis page | See the evidence for one idea             | Source paper and claim, experiments, conclusion history                                                        | 0.2                |

### Interactions that matter most

- **Live without polling the agent.** Curves and status update from the
  event feed; the agent is not involved while a run is in progress.

- **Failure is readable.** A failed card shows the exit reason and the
  last error lines inline, with "Ask why" as the next step.

- **Every number is traceable.** Hovering a metric shows the run, step
  and log file it came from.

- **Agent proposals land as drafts.** "Propose ablations" adds planned
  cards with a dashed border; nothing launches until the user accepts.

- **Baseline is explicit.** Every experiment names its baseline; deltas
  are always against it, never against an implicit "previous run".

### Version 0.1 cut

Board, Table (generic), Detail, Compare and the Launch dialog, on JSON
Lines and TensorBoard logs, for one GPU server. Sweeps, hypothesis
pages, multi-device scheduling and cost tracking come in 0.2 or later.

## Papers

The Papers plugin makes reading part of the research record: every
highlight, note and claim is tied to a passage and a project, and the
reader always shows what you already know or tested about the paper's
ideas. This plugin also backs the standalone paper-reader app; the app
is the same reader running outside the dashboard on the /v1 API.

<img src="plugin-ux-media/media/image3.png"
style="width:6in;height:3.5625in" alt="Papers reader · mock-up" />

Papers reader · mock-up

The page sits on the left; the side panel holds notes, the agent and the
related-work view. The dashed card is an agent proposal waiting for
acceptance.

### Records

| Type       | Fields                                                                                                             | Links                                        |
|------------|--------------------------------------------------------------------------------------------------------------------|----------------------------------------------|
| Paper      | title, authors, year, venue, arXiv id or DOI, PDF artifact, status (inbox, to_read, reading, read, archived), tags | in --\> Project, cites --\> Paper            |
| Passage    | paper, page, section, character span, text excerpt                                                                 | of --\> Paper                                |
| Note       | text, kind (summary, question, idea, critique)                                                                     | about --\> Passage or Paper                  |
| Claim      | statement, evidence type (result, argument), confidence, stance (supports, contradicts our work)                   | from --\> Passage, tested_by --\> Hypothesis |
| Collection | name, purpose (related work for a paper, reading group)                                                            | contains --\> Paper                          |

The paper's text is chunked by section and indexed into the knowledge
store under the project scope, so recall can cite passages in any
session, not only in the reader.

### Screens

| Screen            | Purpose                      | Key elements                                                                                                      | Version |
|-------------------|------------------------------|-------------------------------------------------------------------------------------------------------------------|---------|
| Library           | Find and triage papers       | Status columns (inbox, to read, reading, read), import by arXiv id, DOI or PDF upload, filters by project and tag | 0.1     |
| Reader            | Read with context            | PDF page, highlights, side panel with Notes, Ask and Related tabs                                                 | 0.1     |
| Paper detail      | Everything about one paper   | Outline, claims, notes, linked hypotheses and experiments, citations in the library                               | 0.1     |
| Reading queue     | Plan reading                 | Ordered list per project with the agent's one-line "why read this"                                                | 0.2     |
| Related-work view | Write a related-work section | A collection grouped by approach, with claims side by side; export to Markdown or BibTeX                          | 0.2     |
| Claim map         | See agreement and conflict   | Claims across papers on one question, grouped by stance                                                           | Later   |

### Agent tools

| Tool                            | Effect                                                                                  |
|---------------------------------|-----------------------------------------------------------------------------------------|
| paper_import(id_or_url)         | Fetch metadata and PDF, create Paper, parse sections, index passages                    |
| paper_outline(paper)            | Section tree with one-line summaries (cached as a Note of kind summary)                 |
| paper_passages(paper, query)    | Return matching passages with ids, for quoting                                          |
| note_create(target, text, kind) | Note on a passage or paper                                                              |
| claims_extract(paper)           | Propose Claims with passage links, as drafts                                            |
| related_in_project(paper)       | Hypotheses, experiments and notes in the project linked to this paper's claims or topic |

### Reading interactions

- **Select, then act.** Selecting text offers Highlight, Note and Ask.
  Ask opens the agent tab with the passage pinned; the agent's answer
  can be saved as a Note in one click.

- **The reader opens a session.** Opening a paper starts (or resumes) a
  session in the project scope with the paper pinned. The compiler adds
  a papers.current slot with the current section and recent highlights.

- **Related is automatic.** The Related tab lists what the substrate
  already holds about this paper's ideas: linked claims, hypotheses,
  experiments and their results. It needs no model call once claims are
  linked.

- **Claims bridge to Experiments.** "Turn into hypothesis" on a claim
  creates a Hypothesis linked to it; this is the hand-off point in the
  cross-plugin flow below.

- **Phone.** The compact view is the library and notes, not the PDF
  reader; reading long papers on a phone is a later concern.

### Version 0.1 cut

Library, Reader, Paper detail; import by arXiv id and PDF upload;
section parsing with pypdf (already a dependency), with an optional
GROBID service for better structure; notes, claims and the Related tab.

## Cross-plugin flow: from a paper to a conclusion

The research loop is the reason Experiments and Papers are built first
and built together. Each step leaves a record, so the loop can be
stopped and resumed days later, from any client.

1.  **Read.** In the Papers reader, the user highlights a method
    paragraph and asks the research agent how it relates to the current
    baseline. The agent answers with the project's experiments table
    already in context.

2.  **Capture.** The agent proposes a Note (linked to the passage) and a
    Claim ("edge-aware pooling helps long-tail predicates"). The user
    accepts both from the draft list.

3.  **Hypothesise.** "Turn this into a hypothesis" creates a Hypothesis
    record linked to the Claim and the Paper. It appears on the
    Experiments board under "open".

4.  **Plan.** The agent proposes an Experiment against the current best
    baseline, with a config diff. The user edits one value and accepts.

5.  **Run.** Launch shows the target (GPU server, its free memory, queue
    length) and asks for confirmation. A Run record starts; the board
    card turns to running with a live curve.

6.  **Watch.** The phone's Home card shows progress; failure brings the
    last lines of the error log, with no model call.

7.  **Compare.** On completion, the compare view opens with the new
    experiment and its baseline side by side. "Ask about this" pins
    both.

8.  **Conclude.** The agent proposes a conclusion for the Hypothesis and
    an insight memory item. Accepting marks the hypothesis supported,
    refuted or inconclusive, and links the result back to the Paper's
    Claim.

9.  **Remember.** The next time any paper on the same method is opened,
    the reader's side panel shows "you tested this: result" from the
    linked records.

No step depends on the chat transcript; each depends only on records and
their links.

## Office and Life: minimal first versions

### Office (version 0.1: tools and records, no custom panel)

Office work happens inside Word, Excel and PowerPoint, which already
have excellent interfaces. The plugin's job is to make documents
first-class in the substrate and let agents work on them, not to rebuild
an editor.

- **Record type DocumentRef:** device, path, file type, title, project,
  last known hash, last edited by. Created when a user or agent touches
  a file through the files capability.

- **Tools:** doc_read (extract text, tables and slide outlines with
  python-docx, openpyxl and python-pptx, already dependencies),
  doc_draft (write a new .docx, .xlsx or .pptx into the project folder
  on the workstation), doc_revise (apply edits to a copy, never the
  original, and return a diff summary), doc_open (open the file on the
  workstation desktop for the user).

- **UI:** generic list of DocumentRefs in the project workspace, record
  cards in chat with "open on workstation" and "show diff". No
  in-browser editor.

- **Waits:** live co-editing, desktop automation of the Office apps
  (needs reliable desktop.control and a Windows automation layer),
  templates library.

### Life (version 0.1: one calendar card)

The life domain needs actions on a phone (orders, calls, payments) that
the system cannot perform yet, and it carries the highest risk of costly
mistakes. Version 0.1 is read-mostly.

- **Record types Appointment and Errand:** title, time, place, people,
  status, source.

- **Connector:** read the user's calendar through an existing connector
  (CalDAV or the providers Octop already integrates) into Appointment
  records.

- **UI:** a Home "Today" card (appointments and errands for today and
  tomorrow) and a compact phone view. Creating an errand from chat
  ("remind me to renew the car registration") uses the existing reminder
  and cron features.

- **Waits:** ordering, price comparison, calls and payments. These need
  the phone capability, per-action confirmation on the phone, spending
  limits per grant and an audit view before they ship. They stay out
  until that safety layer exists.
