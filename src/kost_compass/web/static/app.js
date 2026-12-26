// Convenience only: every amount and order is computed by the server.
'use strict';

const root = document.documentElement;
const still = matchMedia('(prefers-reduced-motion: reduce)');

// --- Theme ---

const toggle = document.querySelector('[data-theme-toggle]');
toggle.hidden = false;
toggle.addEventListener('click', () => {
  root.dataset.theme = getComputedStyle(root).colorScheme === 'dark' ? 'light' : 'dark';
  try { localStorage.setItem('tema', root.dataset.theme); } catch { /* applies to this page only */ }
});

// --- Office days: fetch the same page for another day and swap its live regions ---

const days = document.querySelector('form[data-days]');
let loading;

async function show(url) {
  loading?.abort();
  loading = new AbortController();
  let next;
  try {
    const response = await fetch(url, { signal: loading.signal });
    if (!response.ok) throw new Error(response.status);
    next = new DOMParser().parseFromString(await response.text(), 'text/html');
  } catch (error) {
    if (error.name !== 'AbortError') location.assign(url);
    return false;
  }
  swap(next);
  history.replaceState(null, '', url);
  return true;
}

const key = item => `${item.closest('[data-live]').id} ${item.dataset.offer}`;
const offset = item => item.getBoundingClientRect().top - item.closest('[data-live]').getBoundingClientRect().top;

function swap(next) {
  const places = new Map([...document.querySelectorAll('[data-offer]')].map(item => [key(item), offset(item)]));
  const figures = new Map([...document.querySelectorAll('[data-n]')].map(item => [item.dataset.n, item.textContent]));
  const picked = [...document.querySelectorAll('input[name=pilih]:checked')].map(box => box.value);
  const opened = [...document.querySelectorAll('[data-live] details')].map(item => item.open);

  document.querySelectorAll('[data-live]').forEach(region => {
    region.replaceChildren(...next.getElementById(region.id).childNodes);
  });
  document.querySelectorAll('input[type=hidden][name=hari]').forEach(input => {
    input.value = next.querySelector('#hari').value;
  });

  document.querySelectorAll('input[name=pilih]').forEach(box => { box.checked = picked.includes(box.value); });
  limitPicks();
  document.querySelectorAll('[data-live] details').forEach((item, i) => { item.open = opened[i]; });

  document.querySelectorAll('[data-n]').forEach(item => {
    if (figures.has(item.dataset.n) && figures.get(item.dataset.n) !== item.textContent) {
      item.classList.add('changed');
      setTimeout(() => item.classList.remove('changed'), 700);
    }
  });
  if (still.matches) return;
  document.querySelectorAll('[data-offer]').forEach(item => {
    const moved = places.has(key(item)) ? places.get(key(item)) - offset(item) : 0;
    if (moved) {
      item.animate([{ transform: `translateY(${moved}px)` }, { transform: 'none' }],
        { duration: 250, easing: 'cubic-bezier(.2, .8, .2, 1)' });
    }
  });
}

if (days) {
  const slider = days.elements.hari;
  const output = days.querySelector('output');
  const before = days.elements.sebelum;
  slider.addEventListener('input', () => {
    output.textContent = slider.value;
    const query = new URLSearchParams(location.search);
    query.set('hari', slider.value);
    if (before) query.set('sebelum', before.value);
    show(`${location.pathname}?${query}`);
  });
  // The value to go back to is the one before this drag or key press.
  slider.addEventListener('change', () => { if (before) before.value = slider.value; });
  days.addEventListener('submit', event => event.preventDefault());

  document.addEventListener('click', async event => {
    const link = event.target.closest('a[data-same-page]');
    if (!link || event.button || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    if (!await show(link.href)) return;
    slider.value = new URLSearchParams(location.search).get('hari');
    output.textContent = before.value = slider.value;
    slider.focus({ preventScroll: true });
  });
}

// --- Sorting, selection and copying ---

document.addEventListener('click', event => {
  const button = event.target.closest('button[data-sort]');
  if (!button) return;
  const table = button.closest('table');
  const body = table.tBodies[0];
  const header = button.closest('th');
  const direction = header.getAttribute('aria-sort') === 'ascending' ? -1 : 1;
  table.querySelectorAll('th[aria-sort]').forEach(th => th.removeAttribute('aria-sort'));
  header.setAttribute('aria-sort', direction === 1 ? 'ascending' : 'descending');
  const value = row => row.querySelector(`[data-key="${button.dataset.sort}"]`).dataset.v;
  body.append(...[...body.rows].sort((a, b) => {
    const x = value(a), y = value(b);
    // Unknown values stay at the bottom in both directions.
    if (x === '' || y === '') return (x === '') - (y === '');
    return direction * (Number(x) - Number(y));
  }));
});

function limitPicks() {
  const boxes = [...document.querySelectorAll('input[name=pilih]')];
  const full = boxes.filter(box => box.checked).length >= 3;
  boxes.forEach(box => { box.disabled = full && !box.checked; });
}
document.addEventListener('change', event => { if (event.target.name === 'pilih') limitPicks(); });

document.addEventListener('click', async event => {
  const button = event.target.closest('button[data-copy]');
  if (!button) return;
  const note = button.nextElementSibling;
  try {
    await navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent);
    note.textContent = 'Disalin.';
  } catch {
    note.textContent = 'Tidak bisa menyalin. Pilih teksnya secara manual.';
  }
});
