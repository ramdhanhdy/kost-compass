// Runs before the first paint so a saved theme does not flash.
'use strict';
try {
  const saved = localStorage.getItem('tema');
  if (saved === 'dark' || saved === 'light') document.documentElement.dataset.theme = saved;
} catch { /* storage is blocked: follow the system */ }
