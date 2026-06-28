# Last Look

*The last look at an outbound payment before the money leaves, by reading the documents that govern it.*

One on-prem agent reads a payment instruction and the documents you already hold about that
counterparty, then returns one consolidated answer: should this leave (it catches the ones that pay an
account your own documents have retired), when should it leave (the last safe day, read from the
contract), and what it means for your cash. One flow, one outcome.

The split the demo is built to show: **the model only extracts, plain code decides.** Mistral OCR plus
an extraction call turn each unstructured document into structured facts (the account on the
instruction, the account change on a signed addendum, the account approved at onboarding) and keep the
controlled vendor master current. A deterministic check then decides by set membership and cites the
document that retired the account. The money decision is never the model's, and an invoice is never an
account authority.

Built by Ihor Hulida, for the Mistral Document Intelligence PM role.

## Run it

The demo makes a live Mistral call on every model step, so it needs a Python with `mistralai`
installed and a `MISTRAL_API_KEY` reachable:

```bash
PYTHONPATH=src <python-with-mistralai> serve.py     # http://127.0.0.1:8200
```

Each step you click fires a real call: OCR reads a document and an extraction call pulls its data
model, or the contract is read into the timing rules. The deterministic steps (the account check, the
decision, the timing and cash math) run as plain code. The server fails closed: any failed call returns
a 503 and the step shows it, never a fabricated result. There is no replay of a precomputed run, so a
green read or approved-list step always means the model genuinely produced the facts on that click. The
contract extraction is the one cached artefact, keyed by a content hash, so the first release that needs
it pays the parse (about four seconds) and later runs reuse it.

### The API key

Put your Mistral key in `.env` (gitignored, it never leaves your machine):

```bash
cp .env.example .env       # then edit .env: MISTRAL_API_KEY=sk-...
```

or `export MISTRAL_API_KEY=...` in your shell. The key is never committed and never built into the
image. (`_mistral.load_key` also falls back to a sibling `../mistral-2026/.env` if one exists.)

### Docker

```bash
cp .env.example .env        # add your MISTRAL_API_KEY
docker compose up           # builds, then serves on http://127.0.0.1:8200
```

The key is read from `.env` at runtime and handed to the container; it is not in the image. (Plain
`docker build -t last-look . && docker run -e MISTRAL_API_KEY=sk-... -p 8200:8200 last-look` works too.)

## The demo, three acts

- **Act 1, the deck.** A stepped intro that sets up the world and the trap: the payment that takes you
  down goes to an account you have paid a hundred times, on a day nobody looks twice. Ends with a door
  into the desk.
- **Act 2, the desk.** You pick a payment and press Run, then watch the agent work it stage by stage,
  with the real work visible: it reads the document (OCR plus extraction of the data model), updates the
  vendor master from the authoritative account document (OCR plus extraction), checks the account against
  that controlled list (deterministic), decides, and then either holds the money and corrects the cash, or reads the
  contract for the terms (cached after the first time), sets the last safe day, and books the cash. The
  consolidated verdict assembles as the result. The run has two different counterparties: one releases
  and gets timed, one holds on a retired account. After both run, the governance proof and the forward
  book appear.
- **Act 3, the closing.** A short close, ending on a truth slide that states exactly what is live, what
  is cached, what is deterministic code, and what is synthetic. Every claim on it was checked against
  the source.

## What is live, and what is staged

- **Live, on the Mistral API, one call per step you click:** OCR reads the instruction and the
  authoritative account document (the signed bank-change addendum or the onboarding verification) off
  their images (`mistral-ocr-latest`); an extraction call pulls the structured facts
  (`mistral-medium-latest`); and on a release, OCR plus extraction read the contract into the rules (the
  first time, cached after).
- **Derived, then cached:** the timing rules, extracted once from the contract, cached on disk by a
  content hash, reused on every later release until the contract changes.
- **Deterministic code, no model:** the approved-accounts check, the release/hold/callback decision,
  the last-safe-day math, the forward-book sums, and the governance rates.
- **Synthetic, authored:** the documents and the ground-truth labels. No payment rail or bank is wired;
  the callback is a verdict, not an action. No money moves.

## The scenario

A mid-market fund's outbound run, with two counterparties. One is a clean payment to an inland-logistics
supplier (Rhine Marine Logistics) that releases and gets timed to the last safe day (the net-30 due date). The other is a
poisoned payment to a critical bunkering supplier (Meridian) that points at the supplier's superseded
account, which every other control passes because that account is the most normal thing in its history.
The model reads Meridian's signed bank-change addendum, moves the vendor master to the new account and
retires the old one, and the deterministic check holds the payment because its account is the one the
vendor master retired. The data is disclosed-synthetic.

## Layout

```
serve.py                 stdlib server: per-step live engine (/api/step), fail-closed, port 8200
src/lastlook/            the engine
  ocr.py                 live OCR (mistral-ocr-latest)
  accounts.py            LLM extracts account facts; deterministic build-approved + check (the defend facet)
  rules.py               extract contract terms once, cache by hash, reuse (the second Document AI use)
  terms.py timing.py forwardbook.py reconcile.py   deterministic math
  pipeline.py run.py     assemble one consolidated verdict per instruction; run the inbox (deterministic)
  evalharness.py         the governance rates
  verdict.py models.py   the shared types
scenarios/payment/       the synthetic corpus
  cp/<cp>/               one counterparty's held corpus (vendor, contract, invoices, change_letter?)
  inbox.json oracle.json the run and the labels
  docs/                  the rendered document images OCR reads
web/                     the three-act UI (index.html, app.js, styles.css)
tests/                   the offline integration regression
```

## Self-checks

```bash
PYTHONPATH=src python3 tests/test_defend_facet.py     # real fixtures, deterministic, offline
python3 scenarios/payment/_validate.py                # the two-counterparty fixture invariants
for m in reconcile verdict evidence accounts terms timing forwardbook rules pipeline run evalharness; do
  PYTHONPATH=src python3 src/lastlook/$m.py; done      # each module's own check
PYTHONPATH=src <python-with-mistralai> scripts/smoke_live.py   # live end-to-end (needs the key)
```
