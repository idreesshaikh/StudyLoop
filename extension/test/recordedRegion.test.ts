import { test } from 'node:test';
import assert from 'node:assert/strict';
import { recordedRegion } from '../src/core/recordedRegion';
import { StuckRegion } from '../src/core/types';

const ROOT = '/Users/participant/study';

/** Stands in for VS Code's workspace lookup: undefined outside the folder. */
function inWorkspace(file: string): string | undefined {
  return file.startsWith(`${ROOT}/`) ? file.slice(ROOT.length + 1) : undefined;
}

function region(file: string): StuckRegion {
  return {
    file,
    startLine: 40,
    endLine: 46,
    reason: 'dwell',
    evidenceMs: 90_000,
  };
}

test('a recorded stuck region names its file relative to the workspace', () => {
  const shown = region(`${ROOT}/src/inventory.py`);

  assert.deepEqual(recordedRegion(shown, inWorkspace), {
    ...shown,
    file: 'src/inventory.py',
  });
  // The prompt still needs the full path to find the editor.
  assert.equal(shown.file, `${ROOT}/src/inventory.py`);
});

test('a stuck region outside the workspace is recorded as external', () => {
  const recorded = recordedRegion(
    region('/Users/participant/notes/todo.py'),
    inWorkspace,
  );

  assert.equal(recorded.file, 'external');
  assert.doesNotMatch(JSON.stringify(recorded), /participant/);
});
