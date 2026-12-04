import assert from 'node:assert/strict';

const repairable = new Set(['fixture', 'ci', 'environment']);
const categories = new Set([...repairable, 'uac', 'credentials', 'authorization', 'human_decision', 'manual_acceptance', 'external']);
const text = value => typeof value === 'string' && value.trim().length > 0;

export function validateBlockage(blockage) {
  assert(blockage && ['repairable', 'external'].includes(blockage.kind), 'invalid blockage kind');
  assert(Object.keys(blockage).every(key => ['kind', 'category', 'evidence', 'action'].includes(key)), 'unknown blockage field');
  assert(categories.has(blockage.category), 'invalid blockage category');
  assert(text(blockage.evidence) && text(blockage.action), 'blockage needs concrete evidence and an action');
  assert(blockage.kind !== 'repairable' || repairable.has(blockage.category), 'external authority cannot be classified as repairable');
  return blockage;
}

export function repairableBlock(review) {
  if (review?.verdict !== 'BLOCKED' || !review.blockage) return false;
  try { return validateBlockage(review.blockage).kind === 'repairable'; }
  catch { return false; } // Old or invalid evidence never grants a repair dispatch.
}

export function combinedBlockage(blocked) {
  for (const entry of blocked) if (entry.result.blockage) validateBlockage(entry.result.blockage);
  const external = blocked.find(entry => entry.result.blockage?.kind === 'external');
  if (external) return structuredClone(external.result.blockage);
  if (!blocked.length || !blocked.every(entry => repairableBlock(entry.result))) return null;
  const prefix = entry => `[${entry.label || entry.key}] `;
  const category = blocked.every(entry => entry.result.blockage.category === blocked[0].result.blockage.category)
    ? blocked[0].result.blockage.category : 'environment';
  return { kind: 'repairable', category,
    evidence: blocked.map(entry => prefix(entry) + entry.result.blockage.evidence).join('\n'),
    action: blocked.map(entry => prefix(entry) + entry.result.blockage.action).join('\n') };
}
