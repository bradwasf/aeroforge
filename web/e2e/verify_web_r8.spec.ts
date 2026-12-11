/**
 * Verifier round 8 (web-verification.md §18): RW37, the new-project dialog's stale closure.
 *
 * `NewProjectDialog.onFile` reads `name` from the render in which the file was chosen; after
 * `await f.text()` it calls `setName(meta.name)` if that captured value was empty. A name typed
 * while the file is still being read is therefore replaced by the model's name. The full e2e
 * run hit it under load: V9 and L2 failed because their projects were created under the
 * model's name ("already exists" on the second). Here `File.prototype.text` is delayed so the
 * typing always comes first: a deterministic reproducer. `test.fail()` is Playwright's strict
 * expected failure: it reports an error if the test starts passing.
 */
import { expect, test } from './fixtures';

const MODEL = process.env.AEROFORGE_E2E_MODEL;

test('RW37: a name typed while the model file is read is kept', async ({ page }) => {
  test.fail(true, 'RW37 (Info, pre-existing): onFile overwrites a typed project name with meta.name');
  if (!MODEL) throw new Error('AEROFORGE_E2E_MODEL not set — run through `npm run e2e`');
  await page.addInitScript(() => {
    const text = File.prototype.text;
    File.prototype.text = function (this: File) {
      return new Promise<string>((resolve) => setTimeout(() => resolve(text.call(this)), 1500));
    };
  });
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  await page.getByTestId('new-project').click();
  const dlg = page.getByTestId('new-project-dialog');
  await dlg.getByTestId('np-file').setInputFiles(MODEL);
  await dlg.getByTestId('np-name').fill('typed by the user');
  await page.waitForTimeout(2500); // the delayed read has finished
  await expect(dlg.getByTestId('np-name')).toHaveValue('typed by the user', { timeout: 1000 });
});
