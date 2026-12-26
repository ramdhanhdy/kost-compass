// Convenience only: every amount and order is computed by the server.
'use strict';

document.querySelectorAll('form[data-autosubmit]').forEach(form => {
  const slider = form.querySelector('input[type=range]');
  const output = form.querySelector('output');
  slider.addEventListener('input', () => { output.textContent = slider.value; });
  slider.addEventListener('change', () => form.requestSubmit());
  // Each arrow key reloads the page; keep a keyboard user on the slider.
  if (new URLSearchParams(location.search).has('sebelum')) slider.focus({ preventScroll: true });
});

document.querySelectorAll('table.sortable').forEach(table => {
  const body = table.tBodies[0];
  table.querySelectorAll('button[data-sort]').forEach(button => {
    button.addEventListener('click', () => {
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
  });
});

const pick = document.querySelector('#pilih-form');
if (pick) {
  const boxes = [...pick.querySelectorAll('input[name=pilih]')];
  boxes.forEach(box => box.addEventListener('change', () => {
    const full = boxes.filter(b => b.checked).length >= 3;
    boxes.forEach(b => { b.disabled = full && !b.checked; });
  }));
}

document.querySelectorAll('button[data-copy]').forEach(button => {
  button.addEventListener('click', async () => {
    const note = button.nextElementSibling;
    try {
      await navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent);
      note.textContent = 'Disalin.';
    } catch {
      note.textContent = 'Tidak bisa menyalin; pilih teksnya secara manual.';
    }
  });
});
