/**
 * Independent verification of always-present assistant and default agent mode (criteria E5 in
 * validation/reports/ai-agents-verification.md, written before this ran).
 *
 *  A1  Nothing installed: after Re-scan the panel shows ONE calm line ("No AI agent found…"),
 *      no dialog, no role=alert banner, no toast; Send is disabled; the rest of the app keeps
 *      working (other tabs open, the projects API answers).
 *  A2  The CLI appears without a restart: putting the fake back and pressing Re-scan makes the
 *      provider ready, and Agent mode is on by default — no settings change needed.
 *  A3  No enable switch anywhere: the status API has no `enabled` key and the page has no
 *      control that enables/disables the assistant itself.
 *
 * The only agent CLI is the e2e fake (tests/fake_agents) in AEROFORGE_E2E_AGENTS/bin; it is
 * hidden by renaming it inside that private folder and restored in `finally`.
 */
import { existsSync, renameSync } from 'node:fs';
import path from 'node:path';
import { expect, test, type Page } from './fixtures';

const AGENTS = process.env.AEROFORGE_E2E_AGENTS;

async function openAssistant(page: Page) {
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  await page.getByTestId('tab-assistant').click();
  await expect(page.getByTestId('assistant')).toBeVisible();
}

test('verify/ai: quiet when no agent, picked up on re-scan, agent mode default, no enable switch', async ({ page, request }) => {
  if (!AGENTS) throw new Error('AEROFORGE_E2E_AGENTS not set — run through `npm run e2e`');
  const fake = path.join(AGENTS, 'bin', 'claude');
  const hidden = path.join(AGENTS, 'claude.hidden');
  expect(existsSync(fake)).toBe(true);
  renameSync(fake, hidden);
  try {
    await openAssistant(page);
    await page.getByTestId('assistant-rescan').click();
    const line = page.getByTestId('assistant-not-connected');
    await expect(line).toBeVisible();
    await expect(line).toHaveCount(1);
    await expect(line).toContainText('No AI agent found');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(page.getByRole('alertdialog')).toHaveCount(0);
    await expect(page.locator('[class*="toast"]')).toHaveCount(0);
    await expect(page.getByTestId('assistant-send')).toBeDisabled();
    await expect(page.getByTestId('agent-mode')).toBeChecked();
    const st = await (await request.get('/api/assistant')).json();
    expect(st.available).toBe(false);
    expect('enabled' in st).toBe(false);
    // the rest of the app is unaffected
    expect((await request.get('/api/projects')).ok()).toBe(true);
    await page.getByTestId('tab-graph').click();
    await expect(page.getByRole('alert')).toHaveCount(0);
    await page.getByTestId('tab-assistant').click();
  } finally {
    if (existsSync(hidden)) renameSync(hidden, fake);
  }
  await page.getByTestId('assistant-rescan').click();
  await expect(page.getByTestId('provider-claude')).toHaveAttribute('data-state', 'ready');
  await expect(page.getByTestId('assistant-not-connected')).toHaveCount(0);
  await expect(page.getByTestId('agent-mode')).toBeChecked();
  await expect(page.getByTestId('assistant-send')).toBeDisabled(); // empty input only
  await page.getByTestId('assistant-input').fill('hello');
  await expect(page.getByTestId('assistant-send')).toBeEnabled();
  // no control that switches the assistant itself on or off
  await expect(page.getByText(/(enable|disable|turn (on|off)) (the )?(ai|assistant)/i)).toHaveCount(0);
  await expect(page.getByRole('checkbox', { name: /assistant/i })).toHaveCount(0);
});
