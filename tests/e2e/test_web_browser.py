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

    def open(self, path: str, width: str = '1440', theme: str = 'dark'):
        context = self.browser.new_context(viewport=WIDTHS[width], base_url=self.base, color_scheme=theme)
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

    def test_hero_slider_reranks_in_place_and_keeps_the_scenario(self):
        page = self.open('/?anggaran=2900000')
        rows = page.get_by_test_id('offers').locator('tbody tr')
        page.get_by_label('Pilih kamar C').check()
        for _ in range(16):
            page.get_by_role('slider').press('ArrowLeft')
        expect(page.get_by_role('heading', level=1)).to_have_text('Kamar A lebih hemat Rp120.000 per bulan')
        expect(page.get_by_test_id('days')).to_have_text('4')
        self.assertEqual(rows.evaluate_all('r => r.map(i => i.dataset.offer)'), ['A', 'B', 'C'])
        expect(page.get_by_label('Pilih kamar C')).to_be_checked()
        # The form and every link carry the new day and the earlier limits.
        self.assertEqual(page.locator('.scenario input[name=hari]').input_value(), '4')
        page.get_by_role('link', name='Rincian biaya', exact=True).click()
        self.assertIn('anggaran=2900000', page.url)
        self.assertIn('hari=4', page.url)

    def test_theme_follows_the_system_until_it_is_switched(self):
        page = self.open('/', theme='light')
        scheme = 'getComputedStyle(document.documentElement).colorScheme'
        self.assertEqual(page.evaluate(scheme), 'light')
        page.get_by_role('button', name='Ganti tema').click()
        page.reload()
        self.assertEqual(page.evaluate(scheme), 'dark')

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

    def test_cited_spans_are_full_touch_targets_without_overlap(self):
        for width in WIDTHS:
            for room in 'ABC':
                with self.subTest(width=width, room=room):
                    page = self.open(f'/bukti?kamar={room}', width)
                    # Each line of a wrapped span is its own target; its edges must belong to that span.
                    lines = page.get_by_test_id('source-text').locator('a').evaluate_all('''links => links.flatMap(
                        link => [...link.getClientRects()].map(r => ({height: r.height, own: [r.top + 1, r.bottom - 1]
                            .every(y => link.contains(document.elementFromPoint(r.left + r.width / 2, y)))})))''')
                    self.assertTrue(lines)
                    for line in lines:
                        self.assertGreaterEqual(round(line['height'], 1), 44)
                        self.assertTrue(line['own'])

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
        if save:
            self.open('/', theme='light').screenshot(path=SHOTS / 'bandingkan-1440-light.png', full_page=True)


if __name__ == '__main__':
    unittest.main()
