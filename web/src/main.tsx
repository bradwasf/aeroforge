import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import 'uplot/dist/uPlot.min.css';
import './styles/tokens.css';
import './styles/base.css';
import { App } from './App';
import { bootstrapToken } from './api/auth';
import { installTheme } from './lib/theme';
import { startDirtyReporting } from './state/dirty';

// before any API call: move the launch token from the URL fragment into this tab's session
bootstrapToken();
installTheme();
startDirtyReporting();

const el = document.getElementById('root');
if (!el) throw new Error('#root missing');
createRoot(el).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
