// AeroForge "Updates & Data" window. Talks only to the shell's own commands over Tauri IPC
// (this local page is the only one with a capability); no network access from here.
'use strict';
const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);
let snap = null;

function fmtBytes(n) {
  if (n == null) return '?';
  const u = ['B', 'KiB', 'MiB', 'GiB'];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
}

function show(id, on) { $(id).hidden = !on; }

function renderPhase(p) {
  const st = $('status');
  st.classList.remove('error');
  ['download', 'install', 'confirm', 'cancel', 'progress-wrap', 'notes'].forEach((id) => show(id, false));
  $('check').disabled = false;
  switch (p.phase) {
    case 'disabled': st.textContent = `Updating is disabled in this build: ${p.reason}`; $('check').disabled = true; break;
    case 'idle': st.textContent = 'Not checked in this session.'; break;
    case 'checking': st.textContent = 'Checking…'; $('check').disabled = true; break;
    case 'up_to_date': st.textContent = 'AeroForge is up to date.'; break;
    case 'available':
      st.textContent = `Version ${p.version} is available.`;
      if (p.notes) { $('notes').textContent = p.notes; show('notes', true); }
      show('download', true); break;
    case 'downloading': {
      st.textContent = `Downloading ${p.version}…`;
      show('progress-wrap', true);
      const pr = $('progress');
      if (p.total) { pr.max = p.total; pr.value = p.received; } else { pr.removeAttribute('value'); }
      $('progress-text').textContent = `${fmtBytes(p.received)} of ${fmtBytes(p.total)}`;
      $('check').disabled = true; break;
    }
    case 'ready': st.textContent = `Version ${p.version} is downloaded and its signature verified.`; show('install', true); break;
    case 'deferred': st.textContent = `Installation of ${p.version} is waiting: ${p.reason}. AeroForge will ask you again when nothing would be interrupted.`; show('cancel', true); break;
    case 'awaiting_confirmation': st.textContent = `Nothing is running now. Install ${p.version} and restart AeroForge?`; show('confirm', true); show('cancel', true); break;
    case 'installing': st.textContent = `Installing ${p.version}… AeroForge will restart.`; $('check').disabled = true; break;
    case 'error': st.textContent = p.message; st.classList.add('error'); break;
    default: st.textContent = JSON.stringify(p);
  }
}

function describeState(s, label) {
  if (!s) return `${label}: not checked yet`;
  switch (s.state) {
    case 'created': case 'current': return `${label}: OK`;
    case 'ready': return `${label}: OK (${s.detail})`;
    case 'migrated': return `${label}: migrated from version ${s.from} to ${s.to}; backup saved`;
    case 'migration_failed': return `${label}: an upgrade step failed and the previous data was restored (${s.error || s.message}).`;
    case 'newer_than_supported': return `${label}: written by a newer AeroForge (${s.message || `format ${s.found}, this version supports ${s.supported}`}). Nothing was changed. Reinstall the newer version, or restore a backup below.`;
    case 'unreadable': return `${label}: unreadable (${s.error}); defaults are used and the file is left untouched.`;
    default: return `${label}: ${s.message || s.state}`;
  }
}

async function refresh() {
  snap = await invoke('updates_state');
  $('version').textContent = snap.version;
  $('channel-name').textContent = snap.settings.channel;
  $('channel').value = snap.settings.channel;
  $('auto').checked = snap.settings.auto_check === 'on';
  $('auto').disabled = snap.settings.read_only;
  $('channel').disabled = snap.settings.read_only;
  show('ask', snap.settings.auto_check === 'ask' && !snap.settings.read_only && snap.phase.phase !== 'disabled');
  show('testbuild', snap.test_build);
  $('lastcheck').textContent = snap.settings.last_check_unix
    ? `Last successful check: ${new Date(snap.settings.last_check_unix * 1000).toLocaleString()}`
    : 'No successful check yet.';
  $('keyinfo').textContent = snap.key.key_id ? `Update signing key: ${snap.key.key_id} (${snap.key.kind})` : `Update signing key: none (${snap.key.problem})`;
  renderPhase(snap.phase);
  const svc = snap.service.error ? `Service: ${snap.service.error}` : (snap.service.running ? 'Service: running' : 'Service: starting…');
  $('data-status').textContent = [describeState(snap.settings_state, 'Desktop settings'), describeState(snap.home_state, 'Projects and settings'), svc].join(' · ');
  $('datadir').textContent = snap.data_dir;
  await refreshBackups();
  await refreshSolvers();
}

async function refreshBackups() {
  const ul = $('backups');
  ul.replaceChildren();
  let b;
  try { b = await invoke('data_backups'); } catch (e) { ul.textContent = String(e); return; }
  const add = (store, item, label) => {
    const li = document.createElement('li');
    li.textContent = `${label}: ${item.name}${item.intact === false ? ' (damaged)' : ''} `;
    if (item.intact !== false) {
      const btn = document.createElement('button');
      btn.textContent = 'Restore';
      btn.addEventListener('click', async () => {
        if (!window.confirm(`Restore ${label.toLowerCase()} from ${item.name}? The current files are kept aside, not deleted.`)) return;
        try { window.alert(await invoke('data_restore', { store, name: item.name })); } catch (e) { window.alert(String(e)); }
        refresh();
      });
      li.append(btn);
    }
    ul.append(li);
  };
  (b.settings || []).forEach((i) => add('settings', i, 'Desktop settings'));
  (Array.isArray(b.home) ? b.home : []).forEach((i) => add('home', i, 'Projects and settings'));
  if (!ul.children.length) ul.textContent = 'No backups yet (they are made before each data migration).';
}

// Guided installation for solvers that are not bundled on this platform (requirement docs:
// docs/install/solvers.md). Plain text only; nothing here runs or downloads anything.
const GUIDE = {
  xfoil: {
    macos: 'Install a Fortran compiler (e.g. Homebrew: brew install gcc), build XFOIL 6.99 with scripts/build_xfoil.sh from the AeroForge source, then set AEROFORGE_TOOLS_DIR to the tools folder it reports (or put xfoil on your PATH) and restart AeroForge.',
    linux: 'Install gfortran and make from your distribution (e.g. sudo apt install gfortran make), build XFOIL with scripts/build_xfoil.sh from the AeroForge source, then set AEROFORGE_TOOLS_DIR or put xfoil on your PATH and restart AeroForge.',
    windows: 'Install MSYS2, then in a UCRT64 shell: pacman -S --needed make tar patch mingw-w64-ucrt-x86_64-gcc-fortran; build with scripts/build_xfoil.sh and set AEROFORGE_TOOLS_DIR (user environment variable) before starting AeroForge.',
  },
};
GUIDE.avl = Object.fromEntries(Object.entries(GUIDE.xfoil).map(([k, v]) => [k, v.replaceAll('XFOIL 6.99', 'AVL 3.52').replaceAll('xfoil', 'avl').replaceAll('XFOIL', 'AVL')]));

async function refreshSolvers() {
  const ul = $('solvers');
  ul.replaceChildren();
  let c;
  try { c = await invoke('components_status'); } catch (e) { ul.textContent = String(e); return; }
  if (!c.solvers) { ul.textContent = `Not available yet: ${c.error}`; return; }
  for (const s of c.solvers) {
    const li = document.createElement('li');
    li.textContent = s.available ? `${s.name}${s.version ? ` ${s.version}` : ''}: available` : `${s.name}: not available (${s.reason})`;
    const key = Object.keys(GUIDE).find((k) => s.id.toLowerCase().includes(k));
    if (!s.available && key) {
      const p = document.createElement('p');
      p.className = 'muted';
      p.textContent = GUIDE[key][c.platform] || GUIDE[key].linux;
      li.append(p);
    }
    ul.append(li);
  }
  if (!c.solvers.length) ul.textContent = 'No solver adapters are installed in this build.';
  const b = c.bundled;
  $('bundled').textContent = b && b.bundled && b.bundled.length
    ? `Bundled with this installation: ${b.bundled.map((x) => x.name).join(', ')} (licences and corresponding source in the app's runtime/tools folder).`
    : (b && b.reason ? `No external solver binaries are bundled: ${b.reason}` : '');
}

async function act(cmd) {
  try { await invoke(cmd); } catch (e) { $('status').textContent = String(e); $('status').classList.add('error'); }
  refresh();
}

$('check').addEventListener('click', () => act('updates_check'));
$('download').addEventListener('click', () => act('updates_download'));
$('install').addEventListener('click', () => act('updates_request_install'));
$('confirm').addEventListener('click', () => act('updates_confirm_install'));
$('cancel').addEventListener('click', () => act('updates_cancel_install'));
$('releases').addEventListener('click', () => invoke('updates_open_releases'));
$('auto').addEventListener('change', async (e) => { await invoke('updates_set_auto_check', { value: e.target.checked ? 'on' : 'off' }); refresh(); });
$('channel').addEventListener('change', async (e) => { await invoke('updates_set_channel', { value: e.target.value }); refresh(); });
$('ask-on').addEventListener('click', async () => { await invoke('updates_set_auto_check', { value: 'on' }); refresh(); });
$('ask-off').addEventListener('click', async () => { await invoke('updates_set_auto_check', { value: 'off' }); refresh(); });

listen('updates://phase', (e) => renderPhase(e.payload));
listen('updates://refresh', () => refresh());
listen('updates://check', () => act('updates_check'));
refresh();
