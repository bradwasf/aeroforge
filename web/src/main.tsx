import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import 'uplot/dist/uPlot.min.css';
import './styles/tokens.css';
import './styles/base.css';
import { App } from './App';
import { bootstrapAuth, installLaunchListener } from './api/auth';
import { installTheme } from './lib/theme';
import { startDirtyReporting } from './state/dirty';

installTheme();

const el = document.getElementById('root');
if (!el) throw new Error('#root missing');
const root = el;
// Sign in before the first API call: strips the launch code from the URL and exchanges it
// for the token (src/api/auth.ts). bootstrapAuth never throws.
installLaunchListener();
void bootstrapAuth().then(() => {
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
  // tell the service about unsaved edits so a desktop update never discards them
  startDirtyReporting();
});
