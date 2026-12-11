/**
 * Assistant with a fake agent CLI (tests/fake_agents, found through AEROFORGE_AGENT_PATH by
 * the real service): detection shown in the panel, Agent mode on by default, live activity
 * from a real tool call through AeroForge's MCP server and gateway, the agent-applied label,
 * one-click undo, confirmed deletion of a created project, and propose-only mode refusing.
 */
import { chmodSync, existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { expect, test, type APIRequestContext, type Page } from './fixtures';

const MODEL = process.env.AEROFORGE_E2E_MODEL;
const AGENTS = process.env.AEROFORGE_E2E_AGENTS;
const PILOT = '/mass/items/pilot/mass';

function script(steps: unknown[]): void {
  if (!AGENTS) throw new Error('AEROFORGE_E2E_AGENTS not set — run through `npm run e2e`');
  writeFileSync(path.join(AGENTS, 'script.json'), JSON.stringify({ steps }));
}

async function headOf(request: APIRequestContext, pid: string): Promise<{ head: string; head_status: string } | null> {
  const r = await request.get(`/api/projects/${pid}`);
  return r.ok() ? ((await r.json()) as { head: string; head_status: string }) : null;
}

async function openAssistant(page: Page) {
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  await page.getByTestId('tab-assistant').click();
  await expect(page.getByTestId('assistant')).toBeVisible();
}

test('agent mode: live activity, agent-applied label, undo, delete created', async ({ page, request }) => {
  if (!MODEL) throw new Error('AEROFORGE_E2E_MODEL not set — run through `npm run e2e`');
  const model = JSON.parse(readFileSync(MODEL, 'utf8')) as unknown;
  const created = await request.post('/api/projects', { data: { name: 'E2E agent base', id: 'e2e-agent-base', model, message: 'human start' } });
  expect(created.ok(), await created.text()).toBe(true);
  const before = (await headOf(request, 'e2e-agent-base'))!;
  script([
    { call: 'apply_change', args: { project: 'e2e-agent-base', message: 'agent: pilot 70 kg', edits: [{ op: 'replace', path: PILOT, value: '70 kg' }] } },
    { call: 'create_project', args: { name: 'E2E agent new', project_id: 'e2e-agent-new', model } },
    { text: 'Changed the pilot mass and created a project.' },
  ]);

  await openAssistant(page);
  await expect(page.getByTestId('provider-claude')).toHaveAttribute('data-state', 'ready');
  await expect(page.getByTestId('agent-mode')).toBeChecked(); // on by default
  await page.getByTestId('assistant-input').fill('make the pilot lighter and start a new plane');
  await page.getByTestId('assistant-send').click();

  const activity = page.getByTestId('assistant-activity');
  await expect(activity.locator('[data-kind="tool"]')).toHaveCount(2);
  await expect(activity.locator('[data-kind="revision"]').first()).toContainText('agent-applied · unreviewed');
  await expect(activity.locator('[data-kind="project"]')).toContainText('e2e-agent-new');
  await expect(page.getByTestId('assistant-turn').last()).toContainText('Changed the pilot mass');
  const after = (await headOf(request, 'e2e-agent-base'))!;
  expect(after.head).not.toBe(before.head);
  expect(after.head_status).toBe('agent_applied');

  await page.getByTestId('assistant-undo').click();
  await expect(page.getByTestId('assistant-undo-result')).toContainText('Restored e2e-agent-base');
  expect((await headOf(request, 'e2e-agent-base'))!.head).toBe(before.head);
  expect(await headOf(request, 'e2e-agent-new')).not.toBeNull(); // only deleted on confirmation

  page.once('dialog', (d) => void d.accept());
  await page.getByTestId('assistant-delete-created').click();
  await expect.poll(async () => headOf(request, 'e2e-agent-new')).toBeNull();
});

test('propose-only toggle: agent tools are refused', async ({ page, request }) => {
  const before = (await headOf(request, 'e2e-agent-base'))!;
  script([
    { call: 'apply_change', args: { project: 'e2e-agent-base', message: 'agent: try', edits: [{ op: 'replace', path: PILOT, value: '60 kg' }] } },
    { text: 'tried' },
  ]);
  await openAssistant(page);
  await page.getByTestId('agent-mode').uncheck();
  await page.getByTestId('assistant-input').fill('change it');
  await page.getByTestId('assistant-send').click();
  await expect(page.getByTestId('assistant-turn').last()).toContainText('tried');
  await expect(page.getByTestId('assistant-activity').locator('[data-kind="tool"]')).toHaveAttribute('data-ok', 'false');
  expect((await headOf(request, 'e2e-agent-base'))!.head).toBe(before.head);
});

test('antigravity: listed, usable only after the one-time consent, asked again when it changes', async ({ page, request }) => {
  if (!AGENTS) throw new Error('AEROFORGE_E2E_AGENTS not set — run through `npm run e2e`');
  const claude = path.join(AGENTS, 'bin', 'claude');
  const agy = path.join(AGENTS, 'bin', 'agy');
  // a fake agy next to the fake claude (same launcher, other CLI); removed in finally
  writeFileSync(agy, readFileSync(claude, 'utf8').replace("main('claude')", "main('agy')"));
  chmodSync(agy, 0o755);
  try {
    await openAssistant(page);
    await page.getByTestId('assistant-rescan').click();
    const row = page.getByTestId('provider-antigravity');
    await expect(row).toHaveAttribute('data-state', 'consent');
    const text = page.getByTestId('consent-text-antigravity');
    await expect(text).toContainText('can read and write files in its working folder');
    await expect(text).toContainText('can run commands that your own Antigravity settings already allow');
    await expect(text).toContainText("reading AeroForge's own access token");
    let st = await (await request.get('/api/assistant')).json();
    expect(st.provider).toBe('claude'); // not usable yet: the automatic choice stays on Claude
    // the list is folded while another agent is usable (quiet panel): open it as a user would
    await page.getByText('Agents on this machine').click();
    await expect(text).toBeVisible();
    await page.getByTestId('consent-antigravity').click();
    await expect(row).toHaveAttribute('data-state', 'ready');
    await expect(page.getByTestId('consent-text-antigravity')).toHaveCount(0);
    st = await (await request.get('/api/assistant')).json();
    const ag = st.providers.find((p: { id: string }) => p.id === 'antigravity');
    expect(ag.consented && ag.usable).toBe(true);
    // a changed binary asks again
    writeFileSync(agy, readFileSync(agy, 'utf8') + '\n# updated\n');
    await page.getByTestId('assistant-rescan').click();
    await expect(row).toHaveAttribute('data-state', 'consent');
    await expect(row).toContainText('asked again');
    await page.getByTestId('consent-antigravity').click();
    await expect(row).toHaveAttribute('data-state', 'ready');
    await page.getByTestId('consent-withdraw-antigravity').click();
    await expect(row).toHaveAttribute('data-state', 'consent');
  } finally {
    if (existsSync(agy)) rmSync(agy);
  }
  await page.getByTestId('assistant-rescan').click();
  await expect(page.getByTestId('provider-antigravity')).toHaveAttribute('data-state', 'not_found');
});
