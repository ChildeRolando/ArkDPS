import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { validateReview, registerReview, runQueuedReview, reconcileReviews, requestBlockedRepair, completeSameHeadRepair } from './review-queue.mjs';

const HEAD = 'a'.repeat(40), BASE = 'b'.repeat(40), NEXT = 'c'.repeat(40), NUMBER = 94;
const hash = value => createHash('sha256').update(value).digest('hex');
const blockage = (category = 'fixture', kind = 'repairable') => ({ kind, category,
  evidence: 'CI job 42: covering fixture did not own the verification click position; exit 1',
  action: 'Repair the isolated click fixture, retain the failure, and rerun package and rollback acceptance' });
const blocked = classification => ({ verdict: 'BLOCKED', summary: 'Package acceptance cannot complete', findings: [],
  checks: [{ command: 'package acceptance', status: 'FAIL', exit_code: 1 }],
  limitations: ['The original failure must remain visible'], ...(classification ? { blockage: classification } : {}) });

async function fixture(t, mode = 'multica') {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'review-blocked-repair-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const config = { repository: 'owner/example', workspace_id: 'workspace', project_id: 'project', state_dir: dir,
    runtime_root: dir, reviewer_id: 'reviewer-a', fixer_id: 'coder',
    review: { enabled: true, engine: mode === 'multica' ? 'multica' : 'multi', mode: mode === 'multica' ? 'all' : mode },
    delivery: { enabled: true, merge_method: 'squash' } };
  if (mode !== 'multica') config.review.reviewers = [
    { key: 'primary', label: 'Primary', agent_id: 'reviewer-a' },
    { key: 'second', label: 'Second', agent_id: 'reviewer-b' },
  ];
  const issue = { id: '11111111-1111-4111-8111-111111111111', identifier: 'ARK-59',
    workspace_id: config.workspace_id, project_id: config.project_id, status: 'in_review' };
  const pr = { number: NUMBER, state: 'open', draft: false, merged: false, auto_merge: null,
    title: 'ARK-59 Update notes', body: 'Scope', head: { sha: HEAD, ref: 'author/update-notes' },
    base: { sha: BASE, repo: { full_name: config.repository } } };
  const runs = [], calls = { assignments: [], rerun: 0, report: 0, publish: 0, merge: 0, close: 0, blocked: 0 };
  const io = {
    live: async () => structuredClone(pr), issue: async () => structuredClone(issue), issueByKey: async () => structuredClone(issue),
    runs: async () => structuredClone(runs), openPRs: async () => [structuredClone(pr)],
    prepare: async () => path.join(dir, 'review-worktree'), git: async args => args[0] === 'rev-parse' ? pr.head.sha : '',
    assign: async (id, agent) => { assert.equal(id, issue.id); calls.assignments.push(agent); issue.assignee_id = agent; },
    rerun: async () => { calls.rerun++; runs.push({ id: `run-${calls.rerun}`, agent_id: issue.assignee_id, status: 'running' }); },
    statusReview: async () => { issue.status = 'in_review'; },
    statusBlocked: async () => { calls.blocked++; issue.status = 'blocked'; },
    report: async () => { calls.report++; return `https://github.com/owner/example/pull/94#issuecomment-${calls.report}`; },
    publish: async () => { calls.publish++; }, merge: async () => { calls.merge++; }, close: async () => { calls.close++; },
  };
  const file = path.join(dir, 'review-queue', `pr-${NUMBER}.json`);
  const ledger = async () => JSON.parse(await readFile(file, 'utf8'));
  const save = async value => writeFile(file, JSON.stringify(value));
  const tick = () => runQueuedReview(config, NUMBER, io);
  const start = async () => { await registerReview(config, NUMBER, issue.id, io); return tick(); };
  const deliver = async review => {
    const job = await ledger(), value = { head_sha: HEAD, base_sha: BASE, ...review };
    await writeFile(job.result_path, JSON.stringify(value));
    return { file: job.result_path, bytes: await readFile(job.result_path), review: value };
  };
  const round = async (reviews = [blocked(blockage())]) => {
    await start(); const artifacts = [];
    for (const review of reviews) { artifacts.push(await deliver(review)); await tick(); }
    return artifacts;
  };
  const stopped = async (review = blocked()) => { const artifacts = await round([review]); runs.forEach(run => { run.status = 'completed'; }); return artifacts[0]; };
  const request = async () => {
    const job = await ledger();
    return { head_sha: HEAD, base_sha: BASE, result_sha256: hash(await readFile(job.result_path)),
      reason: 'Maintainer authorized fixture repair using the attached CI evidence', blockage: blockage() };
  };
  const dispatchFix = async () => {
    const artifacts = await round(mode === 'all' ? [blocked(blockage()), blocked(blockage('ci'))] : [blocked(blockage())]);
    runs.forEach(run => { run.status = 'completed'; });
    assert.equal((await tick()).status, 'AWAITING_FIX');
    return artifacts;
  };
  const completion = () => ({ head_sha: HEAD, base_sha: BASE, run_id: runs.at(-1).id,
    summary: 'Fixture repaired and the same candidate revalidated',
    checks: [{ command: 'isolated package acceptance and rollback', status: 'PASS', exit_code: 0 }],
    evidence: ['ci://job/43/package-and-rollback.json'] });
  return { dir, config, issue, pr, runs, calls, io, file, ledger, save, tick, start, deliver, round, stopped, request, dispatchFix, completion };
}

test('blockage validation rejects missing evidence and hard external categories disguised as repairable', () => {
  assert.throws(() => validateReview(blocked({ ...blockage(), evidence: '' })), /evidence|action/);
  assert.throws(() => validateReview(blocked({ ...blockage(), action: ' ' })), /evidence|action/);
  for (const category of ['uac', 'credentials', 'authorization', 'human_decision', 'manual_acceptance']) {
    assert.throws(() => validateReview(blocked(blockage(category))), /external|repairable/);
    assert.equal(validateReview(blocked(blockage(category, 'external'))).verdict, 'BLOCKED');
  }
});

for (const mode of ['multica', 'priority', 'all']) {
  test(`${mode}: actionable BLOCKED retains failed evidence and dispatches one fixer after reviewers end`, async t => {
    const f = await fixture(t, mode);
    const artifacts = await f.round(mode === 'all' ? [blocked(blockage()), blocked(blockage('ci'))] : [blocked(blockage())]);
    const reviewed = await f.ledger();
    assert.equal(reviewed.status, 'REPAIR_READY');
    assert.equal(reviewed.last_review.verdict, 'BLOCKED');
    assert.equal(reviewed.last_review.blockage.kind, 'repairable');
    assert(reviewed.last_review.checks.some(check => check.status === 'FAIL' && check.exit_code === 1));
    assert(reviewed.last_review.limitations.some(text => text.includes('original failure')));
    assert.equal((await f.tick()).status, 'WAITING_REVIEW');
    assert.equal(f.calls.assignments.filter(agent => agent === 'coder').length, 0);
    f.runs.forEach(run => { run.status = 'completed'; });
    assert.equal((await f.tick()).status, 'AWAITING_FIX');
    await f.tick(); await f.tick();
    assert.equal(f.calls.assignments.filter(agent => agent === 'coder').length, 1);
    assert.equal(f.calls.rerun, mode === 'all' ? 3 : 2);
    assert.deepEqual([f.calls.publish, f.calls.merge, f.calls.close], [0, 0, 0]);
    for (const artifact of artifacts) assert.deepEqual(await readFile(artifact.file), artifact.bytes);
  });
}

test('an unclassified old BLOCKED remains stopped without changing platform status', async t => {
  const f = await fixture(t); await f.stopped();
  assert.equal((await f.tick()).status, 'NEEDS_ATTENTION');
  assert.equal((await f.tick()).status, 'NEEDS_ATTENTION');
  assert.equal(f.calls.rerun, 1); assert.equal(f.calls.blocked, 0);
});

test('an unknown reviewer run cannot authorize a second fixer dispatch', async t => {
  const f = await fixture(t); await f.round();
  f.runs[0].status = 'unknown';
  await f.tick();
  assert.equal(f.calls.rerun, 1, 'unknown dispatch state must retain the original run rather than launch a fixer');
  assert.equal(f.calls.assignments.includes('coder'), false);
});

test('external UAC blocks the actual issue once and cannot be overridden with an explicit repair request', async t => {
  const f = await fixture(t); const original = await f.stopped(blocked(blockage('uac', 'external')));
  assert.equal(f.issue.status, 'blocked'); assert.equal(f.calls.blocked, 1);
  await f.tick(); await f.tick();
  assert.equal(f.calls.blocked, 1); assert.equal(f.calls.rerun, 1);
  await assert.rejects(requestBlockedRepair(f.config, NUMBER, await f.request(), f.io), /external|unclassified/);
  assert.deepEqual(await readFile(original.file), original.bytes);
});

test('all-reviewer aggregation never converts an external UAC blocker into an actionable aggregate', async t => {
  const f = await fixture(t, 'all');
  await f.round([blocked(blockage()), blocked(blockage('uac', 'external'))]);
  const job = await f.ledger();
  assert.equal(job.status, 'NEEDS_ATTENTION');
  assert.equal(job.last_review.blockage.kind, 'external');
  assert.equal(job.last_review.blockage.category, 'uac');
  assert.equal(f.issue.status, 'blocked'); assert.equal(f.calls.blocked, 1);
  assert.equal(f.calls.assignments.filter(agent => agent === 'coder').length, 0);
});

test('legacy repair requests preserve original result bytes, write independent audit and are idempotent', async t => {
  const f = await fixture(t); const original = await f.stopped(), before = await f.ledger(), input = await f.request();
  const result = await requestBlockedRepair(f.config, NUMBER, input, f.io);
  assert.equal(result.status, 'REPAIR_READY');
  const audit = JSON.parse(await readFile(result.audit_path, 'utf8'));
  assert.deepEqual(audit.input, input);
  assert.equal(audit.result_path, original.file);
  assert.deepEqual((await f.ledger()).last_review, before.last_review);
  assert.deepEqual(await readFile(original.file), original.bytes);
  const again = await requestBlockedRepair(f.config, NUMBER, input, f.io);
  assert.equal(again.already, true); assert.equal(again.audit_path, result.audit_path);
  assert.equal(f.calls.rerun, 1);
  assert.equal((await f.tick()).status, 'AWAITING_FIX');
  await f.tick();
  assert.equal(f.calls.rerun, 2); assert.equal(f.calls.assignments.at(-1), 'coder');
});

test('legacy repair requests reject active or unknown runs and stale candidate, base or result identities', async t => {
  const f = await fixture(t); const original = await f.stopped(), input = await f.request();
  for (const status of ['running', 'queued', 'unknown']) {
    f.runs[0].status = status;
    await assert.rejects(requestBlockedRepair(f.config, NUMBER, input, f.io), /active|unknown|ended/);
  }
  f.runs[0].status = 'completed';
  for (const invalid of [{ ...input, head_sha: NEXT }, { ...input, base_sha: NEXT }, { ...input, result_sha256: '0'.repeat(64) }]) {
    await assert.rejects(requestBlockedRepair(f.config, NUMBER, invalid, f.io), /head|base|candidate|digest/i);
  }
  f.pr.head.sha = NEXT;
  await assert.rejects(requestBlockedRepair(f.config, NUMBER, input, f.io), /head|candidate/i);
  f.pr.head.sha = HEAD; f.pr.base.sha = NEXT;
  await assert.rejects(requestBlockedRepair(f.config, NUMBER, input, f.io), /base|candidate/i);
  assert.equal((await f.ledger()).status, 'NEEDS_ATTENTION');
  assert.equal(f.calls.rerun, 1);
  assert.deepEqual(await readFile(original.file), original.bytes);
});

test('cached repair request edits cannot override the independently audited action or evidence', async t => {
  for (const field of ['action', 'evidence']) {
    const f = await fixture(t); await f.stopped();
    const requested = await requestBlockedRepair(f.config, NUMBER, await f.request(), f.io);
    const auditBytes = await readFile(requested.audit_path), job = await f.ledger();
    const auditHash = job.repair_request.audit_sha256, inputHash = job.repair_request.input_sha256;
    job.repair_request.blockage[field] = 'Unreviewed queue-only replacement';
    await f.save(job);
    assert.equal((await f.tick()).status, 'NEEDS_ATTENTION');
    assert.equal(f.calls.rerun, 1, 'a mutated queue cache must not dispatch the fixer');
    assert.equal(f.calls.assignments.includes('coder'), false);
    assert.equal((await f.ledger()).repair_request.audit_sha256, auditHash);
    assert.equal((await f.ledger()).repair_request.input_sha256, inputHash);
    assert.deepEqual(await readFile(requested.audit_path), auditBytes);
  }
});

test('a saved classified attention record resumes only from its verified same-head artifact', async t => {
  const f = await fixture(t); await f.round();
  const job = await f.ledger(); job.status = 'NEEDS_ATTENTION'; await f.save(job);
  f.runs[0].status = 'completed';
  assert.equal((await f.tick()).status, 'AWAITING_FIX');
  assert((await f.ledger()).history.some(entry => entry.event === 'resume_blocked_repair'));
  assert.equal(f.calls.rerun, 2);
});

test('all-reviewer historical recovery verifies the combined artifact without a synthetic individual review entry', async t => {
  const f = await fixture(t, 'all');
  await f.round([blocked(blockage()), blocked(blockage('ci'))]);
  const job = await f.ledger();
  assert.equal(job.status, 'REPAIR_READY');
  assert.equal(job.native.stage, 'review');
  assert.equal(job.last_review.blockage.kind, 'repairable');
  assert.equal(job.reviews.some(entry => entry.result_path === job.result_path), false,
    'the aggregate artifact must remain distinct from the individual reviewer evidence');
  job.status = 'NEEDS_ATTENTION'; await f.save(job);
  f.runs.forEach(run => { run.status = 'completed'; });
  const resumed = await reconcileReviews(f.config, f.io);
  assert.equal(resumed.tasks.find(task => task.pr_number === NUMBER).status, 'AWAITING_FIX');
  assert.equal(f.calls.assignments.filter(agent => agent === 'coder').length, 1);
  assert.equal(f.calls.rerun, 3);
  assert((await f.ledger()).history.some(entry => entry.event === 'resume_blocked_repair'));
  await reconcileReviews(f.config, f.io);
  assert.equal(f.calls.rerun, 3);
  assert.deepEqual([f.calls.publish, f.calls.merge, f.calls.close], [0, 0, 0]);
});

test('all-reviewer historical recovery rejects a changed aggregate artifact or base', async t => {
  for (const fault of ['artifact', 'base']) {
    const f = await fixture(t, 'all');
    await f.round([blocked(blockage()), blocked(blockage('ci'))]);
    const job = await f.ledger(); job.status = 'NEEDS_ATTENTION'; await f.save(job);
    f.runs.forEach(run => { run.status = 'completed'; });
    if (fault === 'artifact') {
      const changed = JSON.parse(await readFile(job.result_path, 'utf8'));
      changed.summary = 'Queue cache and aggregate artifact now describe different evidence';
      await writeFile(job.result_path, JSON.stringify(changed));
    } else f.pr.base.sha = NEXT;
    const stopped = await reconcileReviews(f.config, f.io);
    assert.equal(stopped.tasks.find(task => task.pr_number === NUMBER).status, 'NEEDS_ATTENTION');
    assert.equal(f.calls.assignments.includes('coder'), false);
    assert.equal(f.calls.rerun, 2);
    assert.deepEqual([f.calls.publish, f.calls.merge, f.calls.close], [0, 0, 0]);
  }
});

test('a stale or damaged saved artifact cannot authorize historical blocked repair', async t => {
  const f = await fixture(t); await f.round();
  const job = await f.ledger(); job.status = 'NEEDS_ATTENTION'; await f.save(job);
  await writeFile(job.result_path, JSON.stringify({ head_sha: NEXT, base_sha: BASE, ...blocked(blockage()) }));
  f.runs[0].status = 'completed';
  assert.equal((await f.tick()).status, 'NEEDS_ATTENTION');
  assert.equal(f.calls.rerun, 1); assert.equal(f.calls.assignments.includes('coder'), false);
});

for (const mode of ['multica', 'priority', 'all']) {
  test(`${mode}: same-head completion waits for its actual fixer and creates a distinct independent review round`, async t => {
    const f = await fixture(t, mode), artifacts = await f.dispatchFix();
    const before = await f.ledger(), input = f.completion(), run = f.runs.at(-1);
    await assert.rejects(completeSameHeadRepair(f.config, NUMBER, { ...input, run_id: f.runs[0].id }, f.io), /matching|fixer|dispatch/);
    const submitted = await completeSameHeadRepair(f.config, NUMBER, input, f.io);
    assert.equal(submitted.status, 'AWAITING_FIX'); assert.equal(submitted.waiting_for_run, true);
    assert.equal((await completeSameHeadRepair(f.config, NUMBER, input, f.io)).already, true);
    assert.equal((await f.tick()).status, 'WAITING_AUTHOR');
    assert.equal(f.calls.rerun, mode === 'all' ? 3 : 2);
    run.status = 'completed';
    f.runs.push({ id: 'unknown-other-run', agent_id: 'other', status: 'unknown' });
    assert.equal((await f.tick()).status, 'WAITING_AUTHOR');
    f.runs.at(-1).status = 'completed';
    assert.equal((await f.tick()).status, 'QUEUED');
    const queued = await f.ledger();
    assert.equal(queued.result_path, undefined); assert.equal(queued.last_review.verdict, 'BLOCKED');
    await f.tick(); const reviewed = await f.ledger();
    assert.equal(reviewed.round, before.round + 1);
    assert.notEqual(reviewed.result_path, before.result_path);
    assert.equal(reviewed.head_sha, HEAD); assert.equal(reviewed.native.stage, 'review');
    await assert.rejects(completeSameHeadRepair(f.config, NUMBER, input, f.io), /current fixer dispatch/,
      'completion from the prior source review cannot be replayed into a new round');
    assert.equal((await f.tick()).status, 'WAITING_REVIEW');
    assert.equal(f.calls.rerun, mode === 'all' ? 4 : 3);
    assert.deepEqual([f.calls.publish, f.calls.merge, f.calls.close], [0, 0, 0]);
    for (const artifact of artifacts) assert.deepEqual(await readFile(artifact.file), artifact.bytes);
  });
}

test('same-head completion rejects stale head/base and failed, unknown or unrelated fixer runs', async t => {
  const f = await fixture(t); await f.dispatchFix(); const input = f.completion(), run = f.runs.at(-1);
  for (const invalid of [{ ...input, head_sha: NEXT }, { ...input, base_sha: NEXT }, { ...input, run_id: 'not-this-dispatch' },
    { ...input, checks: [{ command: 'package acceptance', status: 'FAIL', exit_code: 1 }] }]) {
    await assert.rejects(completeSameHeadRepair(f.config, NUMBER, invalid, f.io));
  }
  for (const status of ['failed', 'cancelled', 'unknown']) {
    run.status = status;
    await assert.rejects(completeSameHeadRepair(f.config, NUMBER, input, f.io), /fixer|repair|matching|cancelled/);
  }
  run.status = 'running'; f.pr.base.sha = NEXT;
  await assert.rejects(completeSameHeadRepair(f.config, NUMBER, input, f.io), /base|candidate/i);
  assert.equal((await f.ledger()).repair_completion, undefined);
  assert.equal(f.calls.rerun, 2);
});

test('cached completion edits cannot replace audited checks or evidence before a new review', async t => {
  for (const field of ['checks', 'evidence']) {
    const f = await fixture(t); await f.dispatchFix();
    const completed = await completeSameHeadRepair(f.config, NUMBER, f.completion(), f.io);
    const auditBytes = await readFile(completed.audit_path), job = await f.ledger();
    const auditHash = job.repair_completion.audit_sha256, inputHash = job.repair_completion.input_sha256;
    if (field === 'checks') job.repair_completion.checks[0].command = 'Unreviewed queue-only check';
    else job.repair_completion.evidence = ['queue-only://unreviewed-evidence'];
    await f.save(job); f.runs.at(-1).status = 'completed';
    assert.equal((await f.tick()).status, 'NEEDS_ATTENTION');
    assert.equal(f.calls.rerun, 2, 'a mutated completion cache must not dispatch the next reviewer');
    assert.equal((await f.ledger()).native.stage, 'fix');
    assert.equal((await f.ledger()).repair_completion.audit_sha256, auditHash);
    assert.equal((await f.ledger()).repair_completion.input_sha256, inputHash);
    assert.deepEqual(await readFile(completed.audit_path), auditBytes);
  }
});

test('base movement after submitting completion stops the stale handoff before a reviewer is dispatched', async t => {
  const f = await fixture(t); await f.dispatchFix();
  await completeSameHeadRepair(f.config, NUMBER, f.completion(), f.io);
  f.runs.at(-1).status = 'completed'; f.pr.base.sha = NEXT;
  assert.equal((await f.tick()).status, 'NEEDS_ATTENTION');
  assert.equal(f.calls.rerun, 2); assert.equal((await f.ledger()).native.stage, 'fix');
});

test('identical legacy repair input in a later same-head round creates a distinct source-bound audit', async t => {
  const f = await fixture(t), original = await f.stopped(blocked());
  const input = await f.request();
  const first = await requestBlockedRepair(f.config, NUMBER, input, f.io);
  const firstAudit = await readFile(first.audit_path);
  assert.equal((await f.tick()).status, 'AWAITING_FIX');
  await completeSameHeadRepair(f.config, NUMBER, f.completion(), f.io);
  f.runs.at(-1).status = 'completed';
  assert.equal((await f.tick()).status, 'QUEUED');
  await f.tick();
  const next = await f.deliver(blocked());
  assert.notEqual(next.file, original.file);
  assert.deepEqual(next.bytes, original.bytes, 'the new round can legitimately produce byte-identical BLOCKED evidence');
  assert.equal((await f.tick()).status, 'NEEDS_ATTENTION');
  f.runs.at(-1).status = 'completed';
  const second = await requestBlockedRepair(f.config, NUMBER, input, f.io);
  assert.equal((await requestBlockedRepair(f.config, NUMBER, input, f.io)).already, true,
    'repeating the request within the second source review remains idempotent');
  assert.equal((await f.tick()).status, 'AWAITING_FIX');
  assert.equal(f.calls.rerun, 4, 'the second source review must dispatch its own fixer');
  assert.notEqual(second.audit_path, first.audit_path);
  const secondAudit = JSON.parse(await readFile(second.audit_path, 'utf8'));
  assert.equal(secondAudit.result_path, next.file);
  assert.equal(secondAudit.round, 2);
  assert.deepEqual(await readFile(first.audit_path), firstAudit, 'the previous audit remains immutable');
  assert.deepEqual(await readFile(original.file), original.bytes);
  assert.equal((await f.tick()).status, 'WAITING_AUTHOR');
  assert.equal(f.calls.rerun, 4);
});

test('an existing audit with another review ownership is rejected instead of reused or overwritten', async t => {
  const f = await fixture(t); await f.stopped();
  const stopped = await f.ledger(), input = await f.request();
  const submitted = await requestBlockedRepair(f.config, NUMBER, input, f.io);
  const audit = JSON.parse(await readFile(submitted.audit_path, 'utf8'));
  audit.workspace_id = 'another-workspace';
  const altered = JSON.stringify(audit);
  await writeFile(submitted.audit_path, altered);
  await f.save(stopped); // Model an interrupted request whose queue write was not committed.
  await assert.rejects(requestBlockedRepair(f.config, NUMBER, input, f.io), /audit|review|request/);
  assert.equal(await readFile(submitted.audit_path, 'utf8'), altered);
  assert.equal((await f.ledger()).status, 'NEEDS_ATTENTION');
  assert.equal(f.calls.rerun, 1);
});
