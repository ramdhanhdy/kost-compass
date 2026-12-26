"""Browser checks in the installed Chrome, against a loopback server with invented data.

Set ``KOST_SCREENSHOTS=1`` to rewrite the images under ``docs/screenshots``.
"""

from __future__ import annotations

import os
import socket
import threading
import time
import unittest
from pathlib import Path

try:
    import uvicorn
    from playwright.sync_api import Error as PlaywrightError, expect, sync_playwright

    from kost_compass.web.app import create_app
except ImportError:
    sync_playwright = None

SHOTS = Path(__file__).resolve().parents[2] / 'docs' / 'screenshots'
WIDTHS = {'360': {'width': 360, 'height': 800}, '1440': {'width': 1440, 'height': 900}}
SCREENS = {
    'bandingkan': '/', 'biaya': '/biaya?kamar=C', 'perubahan': '/perubahan', 'bukti': '/bukti?kamar=C',
    'evaluasi': '/evaluasi',
}


@unittest.skipIf(sync_playwright is None, 'web extra or playwright is not installed')
class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        cls.base = f'http://127.0.0.1:{listener.getsockname()[1]}'
        cls.server = uvicorn.Server(uvicorn.Config(create_app(), log_level='error'))
        cls.thread = threading.Thread(target=cls.server.run, kwargs={'sockets': [listener]}, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls._stop)
        deadline = time.monotonic() + 10
        while not cls.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError('server did not start')
            time.sleep(0.05)
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        try:
            cls.browser = playwright.chromium.launch(channel='chrome')
        except PlaywrightError as error:
            raise unittest.SkipTest(f'Chrome is not available: {error.message.splitlines()[0]}')
        cls.addClassCleanup(cls.browser.close)

    @classmethod
    def _stop(cls):
        cls.server.should_exit = True
        cls.thread.join(10)

    def open(self, path: str, width: str = '1440'):
        context = self.browser.new_context(viewport=WIDTHS[width], base_url=self.base)
        self.addCleanup(context.close)
        page = context.new_page()
        self.outside, self.problems = [], []
        page.on('request', lambda r: r.url.startswith(self.base) or self.outside.append(r.url))
        page.on('pageerror', lambda e: self.problems.append(str(e)))
        page.on('console', lambda m: m.type == 'error' and self.problems.append(m.text))
        page.goto(path)
        return page

    def tearDown(self):
        self.assertEqual(getattr(self, 'outside', []), [])
        self.assertEqual(getattr(self, 'problems', []), [])

    def order(self, page) -> list[str]:
        return page.get_by_test_id('order').locator('li').evaluate_all('items => items.map(i => i.dataset.offer)')

    def test_attendance_slider_flips_the_order_and_undoes(self):
        page = self.open('/perubahan')
        self.assertEqual(self.order(page), ['B', 'A'])
        slider = page.get_by_role('slider')
        slider.focus()
        with page.expect_navigation():
            slider.fill('4')
        self.assertEqual(self.order(page), ['A', 'B'])
        page.get_by_test_id('undo').click()
        expect(page.get_by_test_id('days')).to_have_text('20')
        self.assertEqual(self.order(page), ['B', 'A'])

    def test_electricity_override_and_reset(self):
        page = self.open('/perubahan', '360')
        page.get_by_label('Perkiraan listrik kamar C').fill('150000')
        page.get_by_label('Perkiraan listrik kamar C').press('Enter')
        page.wait_for_url('**u.electricity.C=150000**')
        self.assertEqual(self.order(page), ['C', 'B', 'A'])
        page.get_by_test_id('reset-electricity-C').click()
        expect(page.get_by_test_id('other-C')).to_contain_text('Perlu dicek')
        self.assertEqual(self.order(page), ['B', 'A'])

    def test_incomplete_evidence_is_shown_as_unknown(self):
        page = self.open('/')
        row = page.get_by_test_id('row-C')
        for text in ('Perlu dicek', 'Belum lengkap', 'min. Rp2.340.000', 'belum ada: listrik',
                     'Batas listrik agar sesuai anggaran Rp360.000/bulan', 'Tanyakan biaya listrik bulanan'):
            expect(row).to_contain_text(text)
        page.goto('/bukti?kamar=C')
        expect(page.get_by_test_id('source-text').locator('mark').first).to_be_visible()
        expect(page.get_by_test_id('unresolved')).to_contain_text('listrik')

    def test_sorting_keeps_unknown_last_and_selection_is_limited(self):
        page = self.open('/')
        button = page.get_by_role('button', name='Biaya bulanan biasa')
        rows = page.get_by_test_id('offers').locator('tbody tr')
        for expected in (['B', 'A', 'C'], ['A', 'B', 'C']):
            button.click()
            self.assertEqual(rows.evaluate_all('r => r.map(i => i.dataset.offer)'), expected)
        page.get_by_label('Pilih kamar A').check()
        page.get_by_label('Pilih kamar C').check()
        page.get_by_role('button', name='Bandingkan 2–3 kamar terpilih').click()
        expect(page.get_by_test_id('side-C')).to_be_visible()

    def test_screens_fit_both_widths(self):
        save = os.environ.get('KOST_SCREENSHOTS') == '1'
        if save:
            SHOTS.mkdir(parents=True, exist_ok=True)
        for width in WIDTHS:
            for name, path in SCREENS.items():
                with self.subTest(screen=name, width=width):
                    page = self.open(path, width)
                    expect(page.get_by_test_id('data-simulasi')).to_be_visible()
                    mentions = page.evaluate("document.body.textContent.match(/simulasi/gi).length")
                    self.assertEqual(mentions, 1)
                    overflow = page.evaluate(
                        'document.documentElement.scrollWidth - document.documentElement.clientWidth')
                    self.assertEqual(overflow, 0)
                    if save:
                        page.screenshot(path=SHOTS / f'{name}-{width}.png', full_page=True)


if __name__ == '__main__':
    unittest.main()
