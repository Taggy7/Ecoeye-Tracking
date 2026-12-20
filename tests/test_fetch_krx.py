import datetime as dt
import unittest

import fetch_prices as fp


def data():
    return {'series': {}, 'meta': {}, 'status': {}, 'volume': {}, 'krx_done': ['26.12.03']}


class KrxRetryTest(unittest.TestCase):
    def setUp(self):
        self._key = fp.SERVICE_KEY
        fp.SERVICE_KEY = 'x'

    def tearDown(self):
        fp.SERVICE_KEY = self._key

    def test_retry_then_give_up(self):
        calls = []

        def caller(d):
            calls.append(d)
            return None
        fp.fetch_krx(data(), today=dt.date(2026, 12, 18), caller=caller, pause=lambda s: None)
        self.assertEqual(len(calls), 2 * fp.KRX_GIVE_UP_AFTER)     # 날짜마다 2번, 연속 3일 뒤 중단

    def test_retry_recovers(self):
        seen = {}

        def caller(d):
            seen[d] = seen.get(d, 0) + 1
            return None if seen[d] == 1 else []                    # 첫 시도 실패, 재시도는 응답(데이터 없음)
        fp.fetch_krx(data(), today=dt.date(2026, 12, 18), caller=caller, pause=lambda s: None)
        self.assertTrue(all(v == 2 for v in seen.values()))
        self.assertGreater(len(seen), fp.KRX_GIVE_UP_AFTER)        # 중단하지 않고 끝까지 감

    def test_window_is_25_weekdays(self):
        self.assertEqual(len(fp.recent_weekdays(fp.BACKFILL_WEEKDAYS, dt.date(2026, 12, 18))), 25)


class HealthTest(unittest.TestCase):
    def test_stale_fails(self):
        self.assertEqual(fp.health({'krx_done': ['26.12.03']}, today=dt.date(2026, 12, 18)), 1)

    def test_recent_ok(self):
        self.assertEqual(fp.health({'krx_done': ['26.12.03', '26.12.17']}, today=dt.date(2026, 12, 18)), 0)

    def test_empty_fails(self):
        self.assertEqual(fp.health({}, today=dt.date(2026, 12, 18)), 1)


if __name__ == '__main__':
    unittest.main()
