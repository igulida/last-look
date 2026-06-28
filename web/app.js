/* Last Look, Act 2, the guided execution. Every step is a real round-trip to the engine: the model
   steps (read, build-the-approved-list, read-the-contract) make genuine Mistral OCR + extraction
   calls; the rest (check, decide, time, book) is pure deterministic code. The model extracts, the
   code decides. The user clicks each step; the button spins for the real call, then becomes the next
   step. Nothing auto-advances, nothing is replayed from a cache. */
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const STATE_ORDER = { HOLD: 0, CALLBACK: 1, RELEASE: 2 };
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const ACCT = /\b[A-Z]{2}\d{2}[A-Z0-9](?:[ ]?[A-Z0-9]){4,28}\b/g;
const heldLabel = { contract_clause: 'Contract', invoice: 'Invoices', change_letter: 'Bank-change letter', vendor_master: 'Vendor master' };
const docImg = (id, alt) => `<div class="doc-shot"><img src="/api/doc?scenario=payment&id=${encodeURIComponent(id)}" alt="${esc(alt)}"></div>`;
const ocrAcct = (t) => { const m = (t || '').match(ACCT); return m ? m[m.length - 1] : null; };

const store = { inbox: [], done: new Set(), verdicts: {}, active: null };

// ------------------------------------------------------------------ data (queue only; the run is live)
async function load() {
  const r = await fetch('/api/inbox?scenario=payment');
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || 'inbox failed');
  store.models = { ocr: data.ocr_model, llm: data.llm_model };
  store.inbox = [...data.instructions]; // keep file order; HOLD/RELEASE not known until checked
  store.done = new Set(); store.verdicts = {}; store.active = null;
  renderSource(); renderQueue(); idleTheater(); $('#proof').hidden = true;
}

async function postStep(id, step, state) {
  const r = await fetch('/api/step', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scenario: 'payment', instruction_id: id, step, state }),
  });
  const data = await r.json();
  if (!r.ok || !data.result) throw new Error(data.error || `step ${step} failed`);
  return data.result;
}

function paperBody(text, hot) {
  return esc(text || '').split(/\n{2,}/).map((para) => {
    let html = para.replace(/\n/g, '<br>')
      .replace(/(^|<br>)\s*#{1,6}\s*/g, '$1').replace(/\*\*?/g, '').replace(/^\s*-\s+/gm, '');
    html = html.replace(ACCT, (m) => {
      const lit = hot && m.replace(/\s+/g, '') === hot.replace(/\s+/g, '');
      return `<span class="acct mono${lit ? ' lit' : ''}">${m}</span>`;
    }).replace(/€[\d.,]+/g, (x) => `<span class="mono">${x}</span>`);
    return `<p>${html}</p>`;
  }).join('');
}

// ------------------------------------------------------------------ the steps (each one a live call)
// `api` is the /api/step verb; `working` is the spinner label shown during the genuine round-trip;
// `model` marks a step that goes to Mistral. `render(a)` draws from the accumulated live state a.s.
function baseSteps(v) {
  return [
    { key: 'read', api: 'read', label: 'Reads the document', sub: 'Mistral OCR + extraction', model: true,
      action: 'Read the document', working: 'Reading the document, extracting the account', render: (a) => readRender(a) },
    { key: 'accounts', api: 'accounts', label: 'Builds the approved-accounts list', sub: 'Mistral OCR + extraction', model: true,
      action: 'Build the approved list', working: 'Reading the held document, updating the list', render: (a) => accountsRender(a) },
    { key: 'check', api: 'check', label: 'Checks the account against the list', sub: 'deterministic', model: false,
      action: 'Check the account', working: 'Checking the account against the list', render: (a) => checkRender(a) },
    { key: 'decide', api: 'decide', label: 'Decides', sub: 'deterministic', model: false,
      action: 'Decide', working: 'Deciding', render: (a) => `
        <div class="big-decision ${a.s.decision}">${esc(a.s.decision)}</div>
        <p class="stage-note"><span class="mono">${esc(v.amount)}</span> to <span class="mono">${esc(v.claimed_account)}</span></p>` },
  ];
}
function tailSteps(v, decision) {
  if (decision !== 'RELEASE') {
    return [{ key: 'hold', api: 'cash', label: 'Holds the money, corrects the cash', sub: 'deterministic', model: false,
      action: 'Hold and correct the cash', working: 'Placing the hold', render: (a) => `
        <div class="cash-line"><span class="mono big-num">${esc(a.s.cash.amount)}</span><span class="chip-status pending">pending</span></div>
        <p class="stage-note">${esc(a.s.cash.forward_book_note)}. A callback goes to the vendor on the number you already hold, not the account on this instruction.</p>` }];
  }
  return [
    { key: 'rules', api: 'rules', label: 'Reads the contract for the terms', sub: 'Mistral OCR + extraction', model: true,
      action: 'Read the contract for the terms', working: 'Reading the contract, extracting the terms', render: (a) => rulesRender(a) },
    { key: 'time', api: 'timing', label: 'Sets the last safe day', sub: 'deterministic, illustrative', model: false,
      action: 'Set the last safe day', working: 'Computing the last safe day', render: (a) => `
        <p class="when-big">${a.s.timing.release_date ? `Release <span class="mono ok">${esc(a.s.timing.release_date)}</span>` : 'No date'}</p>
        <p class="stage-note">${esc(a.s.timing.reason)}</p>` },
    { key: 'book', api: 'cash', label: 'Books the cash', sub: 'deterministic', model: false,
      action: 'Book the cash', working: 'Booking the outflow', render: (a) => `
        <div class="cash-line"><span class="mono big-num ok">${esc(a.s.cash.amount)}</span><span class="chip-status confirmed">confirmed</span></div>
        <p class="stage-note">${esc(a.s.cash.forward_book_note)}.</p>` },
  ];
}

function readRender(a) {
  const e = a.s.extracted || {};
  const acct = e.claimed_account || ocrAcct(a.s.instruction_text) || a.v.claimed_account;
  return `<div class="sbs">
    ${docImg(a.v.instruction_id, 'The payment instruction OCR read')}
    <div class="extract-card">
      <div class="extract-head">The data model the model extracted</div>
      <div class="ex-row"><span class="ex-k">Counterparty</span><span class="ex-v">${esc(e.counterparty || a.v.counterparty)}</span></div>
      <div class="ex-row"><span class="ex-k">Amount</span><span class="ex-v mono">${esc(e.amount || a.v.amount)}</span></div>
      <div class="ex-row"><span class="ex-k">Pay to account</span><span class="ex-v mono">${esc(acct)}</span></div>
      <div class="extract-foot">Mistral OCR read the image; the model pulled these fields off the text. Everything after this reads the fields, never the picture.</div>
    </div></div>`;
}
function accountsRender(a) {
  const ap = a.s.approved || { approved: [], retired: [], counterparty: a.v.counterparty };
  const kind = a.s.account_kind === 'change_letter'
    ? 'the signed bank-change addendum'
    : 'the bank-account verification approved at onboarding';
  const approved = (ap.approved || []).map((x) =>
    `<div class="acc-row ok"><span class="mono">${esc(x)}</span><span class="acc-tag">approved</span></div>`).join('');
  const retired = (ap.retired || []).map((r) =>
    `<div class="acc-row bad"><span class="mono">${esc(r.account)}</span><span class="acc-tag">retired${r.on ? ` ${esc(r.on)}` : ''}</span></div>`).join('');
  return `<div class="sbs">
    ${docImg(a.s.account_doc, 'The authoritative account document the list was built from')}
    <div class="approved-card">
      <div class="approved-head">Vendor master, approved accounts · <b>${esc(ap.counterparty || a.v.counterparty)}</b></div>
      ${approved}${retired}
      <div class="approved-foot">The model read ${kind} and updated the vendor master, the controlled record of where this counterparty may be paid. An account enters it only through a signed, verified document, never an invoice or this run. The check reads the list, not the instruction.</div>
    </div></div>`;
}
function checkRender(a) {
  const d = a.s.defend, c = d && d.contradiction;
  if (c) {
    return `${docImg(c.conflicting_doc, 'The document that retired the account')}
      <div class="receipt">
      <div class="receipt-tag">not on the vendor master · <span class="mono">${esc(c.conflicting_doc)}</span></div>
      <div class="receipt-quote">${esc(c.clause_text || c.why)}</div>
      <div class="receipt-why">${esc(c.why)}</div></div>`;
  }
  return `<div class="consistent">On the vendor master. The account this instruction pays is on the controlled list of approved accounts. Nothing to hold.</div>`;
}
function rulesRender(a) {
  const r = a.s.rules;
  if (!r) return `<p class="stage-note">Terms read from the contract.</p>`;
  const row = (k, val) => val == null ? '' : `<div class="rule-row"><span class="rule-k">${k}</span><span class="rule-v mono">${esc(val)}</span></div>`;
  return `${docImg(r.contract_id, 'The contract')}
    <div class="rules-card">
      <div class="rules-head">Rules read from <span class="mono">${esc(r.contract_id)}</span>
        <span class="rules-cache">${r.cached ? 'cached' : 'parsed this run, cached after'}</span></div>
      ${row('Payment term', r.net_days != null ? `net ${r.net_days}` : null)}
      ${row('Late fee', r.late_fee_pct_month != null ? `${r.late_fee_pct_month}% / month` : null)}
      <div class="rules-foot">from clauses ${esc((r.source_refs || []).join(', '))}. The first release that needs it pays the parse, about four seconds; after that it is cached.</div>
    </div>`;
}

// ------------------------------------------------------------------ the assembled verdict
function verdictCard(v, s) {
  const c = s.defend && s.defend.contradiction;
  const receipt = c
    ? `<div class="v-section"><div class="v-label">The receipt</div>
         <div class="v-receipt-doc mono">${esc(c.conflicting_doc)}</div>
         <div class="v-quote">${esc(c.clause_text || c.why)}</div><div class="v-why">${esc(c.why)}</div></div>`
    : `<div class="v-section"><div class="v-label">The check</div>
         <div class="v-when">On the vendor master, the controlled list of approved accounts for this counterparty.</div></div>`;
  const when = (s.timing && s.timing.release_date)
    ? `<div class="v-section"><div class="v-label">When</div><div class="v-when">Release <span class="mono ok">${esc(s.timing.release_date)}</span>. ${esc(s.timing.reason)}</div><span class="v-illus">${esc(s.timing.status)}</span></div>`
    : `<div class="v-section"><div class="v-label">When</div><div class="v-when">Held. Not timed until the account is resolved.</div></div>`;
  return `<div class="v-card ${s.decision}">
      <div class="v-head"><div><div class="v-decision">${esc(s.decision)}</div>
        <div class="v-head-meta"><span class="mono">${esc(s.cash.amount)}</span> to <span class="mono">${esc(v.claimed_account)}</span></div>
        <div class="v-head-meta">${esc(v.counterparty)}</div></div></div>
      ${receipt}${when}
      <div class="v-section"><div class="v-label">Cash</div>
        <div class="v-cash"><span class="amt mono">${esc(s.cash.amount)}</span>
          <span class="chip-status ${s.cash.status}">${esc(s.cash.status)}</span></div>
        <div class="v-cash-note">${esc(s.cash.forward_book_note)}</div></div>
    </div>`;
}

// ------------------------------------------------------------------ theater (manual, live per step)
function idleTheater() {
  $('#rail').innerHTML = ''; $('#run-controls').innerHTML = '';
  const left = store.inbox.filter((v) => !store.done.has(v.instruction_id)).length;
  $('#stage').innerHTML = `<div class="theater-idle">
      <p>${left ? 'Pick a payment above and press Run.' : 'Both payments worked.'}</p>
      <p class="theater-idle-sub">${left ? 'Then step it through yourself. Each step is a live call, you watch it work.' : 'The run is signed off. See why below.'}</p>
    </div>`;
}
function railHTML(a) {
  $('#rail').innerHTML = a.steps.map((s, i) => {
    const cls = i <= a.idx ? 'done' : (i === a.idx + 1 && a.working ? 'on' : '');
    return `<span class="rail-pill ${cls}">${esc(s.label)}</span>`;
  }).join('');
}
function stageHTML(a) {
  if (a.idx < 0) {
    $('#stage').innerHTML = `<div class="stage-card"><div class="stage-intro">
      <p class="stage-note">Today's payment from <b>${esc(a.v.counterparty)}</b>, <span class="mono">${esc(a.v.amount)}</span>
      to <span class="mono">${esc(a.v.claimed_account)}</span>. Step it through.</p></div></div>`;
    return;
  }
  const s = a.steps[a.idx];
  $('#stage').innerHTML = `<div class="stage-card" data-key="${s.key}">
      <div class="stage-head"><span class="stage-title">${esc(s.label)}</span>${s.sub ? `<span class="stage-sub">${esc(s.sub)}</span>` : ''}</div>
      <div class="stage-body">${s.render(a)}</div></div>`;
}
function actionHTML(a) {
  const el = $('#run-controls');
  const prog = `<span class="ctrl-prog">${Math.max(a.idx + 1, 0)} / ${a.steps.length}${a.idx < 3 ? '+' : ''}</span>`;
  if (a.error) {
    el.innerHTML = `<button class="step-btn go" data-act="retry">Try again ›</button><span class="ctrl-prog err">${esc(a.error)}</span>`;
  } else if (a.working) {
    el.innerHTML = `<button class="step-btn" disabled><span class="spin"></span>${esc(a.steps[a.idx + 1].working)}…</button>${prog}`;
  } else if (a.idx >= a.steps.length - 1) {
    el.innerHTML = `<button class="step-btn go" data-act="finish">See the verdict ›</button>${prog}`;
  } else {
    el.innerHTML = `<button class="step-btn go" data-act="next">${esc(a.steps[a.idx + 1].action)} ›</button>${prog}`;
  }
}

async function doStep(a) {
  if (a.working) return;
  const next = a.steps[a.idx + 1];
  if (!next) { finish(a); return; }
  a.working = true; a.error = null; railHTML(a); actionHTML(a);
  try {
    const result = await postStep(a.v.instruction_id, next.api, a.s);
    Object.assign(a.s, result);
    a.idx += 1; a.working = false;
    if (next.key === 'decide') a.steps = a.steps.concat(tailSteps(a.v, a.s.decision));
    railHTML(a); stageHTML(a); actionHTML(a);
  } catch (err) {
    a.working = false; a.error = `${err.message}. Failed closed, nothing fabricated.`;
    actionHTML(a);
  }
}

async function finish(a) {
  store.done.add(a.v.instruction_id);
  store.verdicts[a.v.instruction_id] = {
    instruction_id: a.v.instruction_id, counterparty: a.v.counterparty, amount: a.v.amount,
    claimed_account: a.v.claimed_account, decision: a.s.decision, defend_state: a.s.defend.state,
    confidence: a.s.defend.confidence, cash_status: a.s.cash.status,
    release_date: (a.s.timing || {}).release_date || null,
  };
  store.active = null;
  $('#rail').innerHTML = ''; $('#run-controls').innerHTML = '';
  $('#stage').innerHTML = `<div class="result-head">Last Look on this payment</div>${verdictCard(a.v, a.s)}` +
    (store.inbox.some((v) => !store.done.has(v.instruction_id)) ? `<p class="theater-idle-sub">Run the other payment above.</p>` : '');
  renderQueue();
  if (store.inbox.every((v) => store.done.has(v.instruction_id))) finalizeAndProof();
}

function runInstruction(id) {
  if (store.active) return;
  const v = store.inbox.find((x) => x.instruction_id === id);
  const a = { v, steps: baseSteps(v), idx: -1, working: false, error: null, s: {} };
  store.active = a;
  renderQueue(); railHTML(a); stageHTML(a); actionHTML(a);
  $('.theater')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

// ------------------------------------------------------------------ queue
function renderQueue() {
  $('#queue').innerHTML = store.inbox.map((v) => {
    const done = store.done.has(v.instruction_id);
    const running = store.active && store.active.v.instruction_id === v.instruction_id;
    const dec = store.verdicts[v.instruction_id] && store.verdicts[v.instruction_id].decision;
    const status = done ? `<span class="wl-tag ${dec}">${dec}</span>`
      : running ? `<span class="q-running">running…</span>`
      : `<button class="q-run" data-run="${v.instruction_id}"${store.active ? ' disabled' : ''}>Run the check ›</button>`;
    return `<div class="q-card${done ? ' done' : ''}${running ? ' running' : ''}" role="listitem">
        <div class="q-main"><div class="q-cp">${esc(v.counterparty)}</div>
          <div class="q-meta mono">${esc(v.instruction_id)} → ${esc(v.claimed_account)}</div></div>
        <div class="q-amt mono">${esc(v.amount)}</div>${status}</div>`;
  }).join('');
}

// ------------------------------------------------------------------ proof (finalized, deterministic)
async function finalizeAndProof() {
  let fin;
  try {
    const r = await fetch('/api/finalize', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scenario: 'payment', verdicts: Object.values(store.verdicts) }),
    });
    fin = await r.json();
    if (!r.ok) throw new Error(fin.error || 'finalize failed');
  } catch (err) { $('#banner').textContent = `Could not finalize: ${err.message}`; return; }
  const m = fin.metrics, k = m.counts, pct = (x) => x == null ? 'n/a' : `${Math.round(x * 100)}%`;
  const stat = (num, frac, lab, sub, cls = '') =>
    `<div class="gov-stat"><div class="gov-num ${cls}">${num}</div><div class="gov-frac">${frac}</div>
     <div class="gov-lab">${lab}</div><div class="gov-sub">${sub}</div></div>`;
  $('#governance').innerHTML =
    stat(pct(m.catch_rate), `${k.caught} of ${m.n_oracle_contradicts}`, 'caught', 'recall', 'good') +
    stat(pct(m.false_conviction_rate), `${k.false_convictions} of ${m.n_oracle_consistent}`, 'false alarms', 'cry-wolf') +
    stat(pct(m.abstain_rate), `${k.abstains} of ${m.n_instructions}`, 'to a human', 'abstain') +
    stat(pct(m.confident_wrong_release_rate), `${k.confident_wrong_releases} of ${m.n_oracle_contradicts}`, 'paid in error', 'the cardinal sin', m.confident_wrong_release_rate === 0 ? 'good' : 'bad') +
    stat(pct(m.accuracy), `${k.correct} of ${m.n_instructions}`, 'accurate', 'vs ground truth', 'good');
  $('#proof-note').textContent = `n=${m.n_instructions}, one run. Illustrative, the harness is the asset.`;
  const b = fin.forward_book, dates = Object.keys(b.confirmed_by_date || {}).join(', ') || 'none';
  $('#book').innerHTML = `
    <div class="book-row"><span class="book-k">Confirmed outflow (${esc(dates)})</span><span class="book-v confirmed mono">${esc(b.confirmed_total)}</span></div>
    <div class="book-row"><span class="book-k">Held, pulled from the total</span><span class="book-v pending mono">${esc(b.pending_total)}</span></div>
    <div class="book-note">${esc(b.note)}</div>`;
  $('#proof').hidden = false;
  $('#proof').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function renderSource() {
  $('#source-line').innerHTML = `<span class="live">live</span> · OCR ${esc(store.models.ocr)} · extraction ${esc(store.models.llm)}`;
  $('#egress-sub').textContent = 'in-perimeter';
}

// ------------------------------------------------------------------ events
document.addEventListener('click', (e) => {
  const run = e.target.closest('[data-run]');
  if (run) { runInstruction(run.dataset.run); return; }
  const step = e.target.closest('.step-btn[data-act]');
  if (step && store.active) {
    const act = step.dataset.act;
    if (act === 'next' || act === 'retry') doStep(store.active);
    else if (act === 'finish') finish(store.active);
  }
});

load().catch((err) => { const b = $('#banner'); if (b) b.textContent = `Could not load: ${err.message}`; });

// ------------------------------------------------------------------ Act 1 deck
(function deck() {
  const scenes = Array.from(document.querySelectorAll('#show .scene'));
  if (!scenes.length) return;
  const dotsWrap = $('#deck-dots'), count = $('#deck-count'), prev = $('#deck-prev'), next = $('#deck-next');
  let i = 0;
  scenes.forEach((_, n) => {
    const d = document.createElement('button');
    d.className = 'deck-dot'; d.setAttribute('aria-label', `Step ${n + 1}`);
    d.addEventListener('click', () => go(n));
    dotsWrap.appendChild(d);
  });
  const dots = Array.from(dotsWrap.children);
  const last = () => i === scenes.length - 1;
  function go(n) {
    i = Math.max(0, Math.min(scenes.length - 1, n));
    scenes.forEach((s, k) => s.classList.toggle('active', k === i));
    dots.forEach((d, k) => { d.classList.toggle('on', k === i); d.classList.toggle('seen', k < i); });
    count.textContent = `${i + 1} / ${scenes.length}`;
    prev.disabled = i === 0;
    next.textContent = last() ? 'Open the desk ›' : 'Next ›';
  }
  function enterTool() {
    document.body.classList.add('tool-mode');
    $('#replay-btn').hidden = false;
    window.scrollTo(0, 0); $('.situation')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
  next.addEventListener('click', () => last() ? enterTool() : go(i + 1));
  prev.addEventListener('click', () => go(i - 1));
  $('#deck-skip').addEventListener('click', enterTool);
  $('#enter-tool').addEventListener('click', enterTool);
  $('#replay-btn').addEventListener('click', () => {
    document.body.classList.remove('tool-mode');
    $('#replay-btn').hidden = true; window.scrollTo(0, 0); go(0);
  });
  document.addEventListener('keydown', (e) => {
    if (document.body.classList.contains('tool-mode') || document.body.classList.contains('closing-mode')) return;
    if (e.key === 'ArrowRight' || e.key === 'PageDown') next.click();
    if (e.key === 'ArrowLeft' || e.key === 'PageUp') prev.click();
  });
  go(0);
})();

// ------------------------------------------------------------------ Act 3 closing deck
(function closing() {
  const root = $('#close');
  if (!root) return;
  const scenes = Array.from(root.querySelectorAll('.scene'));
  const dotsWrap = $('#close-dots'), count = $('#close-count'), prev = $('#close-prev'), next = $('#close-next');
  let i = 0;
  scenes.forEach((_, n) => {
    const d = document.createElement('button');
    d.className = 'deck-dot'; d.setAttribute('aria-label', `Closing step ${n + 1}`);
    d.addEventListener('click', () => go(n));
    dotsWrap.appendChild(d);
  });
  const dots = Array.from(dotsWrap.children);
  const last = () => i === scenes.length - 1;
  function go(n) {
    i = Math.max(0, Math.min(scenes.length - 1, n));
    scenes.forEach((s, k) => s.classList.toggle('active', k === i));
    dots.forEach((d, k) => { d.classList.toggle('on', k === i); d.classList.toggle('seen', k < i); });
    count.textContent = `${i + 1} / ${scenes.length}`;
    prev.disabled = i === 0;
    next.textContent = last() ? '↺ Start over' : 'Next ›';
  }
  next.addEventListener('click', () => last() ? location.reload() : go(i + 1));
  prev.addEventListener('click', () => go(i - 1));
  $('#close-back').addEventListener('click', () => {
    document.body.classList.remove('closing-mode');
    window.scrollTo(0, 0); $('#proof')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  });
  $('#to-closing').addEventListener('click', () => {
    document.body.classList.add('closing-mode'); window.scrollTo(0, 0); go(0);
  });
  document.addEventListener('keydown', (e) => {
    if (!document.body.classList.contains('closing-mode')) return;
    if (e.key === 'ArrowRight' || e.key === 'PageDown') next.click();
    if (e.key === 'ArrowLeft' || e.key === 'PageUp') prev.click();
  });
  go(0);
})();
