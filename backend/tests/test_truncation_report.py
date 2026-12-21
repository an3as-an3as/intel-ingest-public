import unittest

from app.truncation_report import summarize


class TruncationReportTests(unittest.TestCase):
    def test_per_stream_coverage(self):
        runs = [
            (1, [{'status': 'success', 'returned': 100, 'total_hits': 400, 'missed_estimate': 300},
                 {'status': 'success', 'returned': 50, 'total_hits': 50, 'missed_estimate': 0}]),
            (1, [{'status': 'error', 'returned': 0, 'total_hits': None}]),
            (2, [{'status': 'success', 'returned': 20, 'total_hits': None, 'missed_estimate': None}]),
            (3, None),
        ]
        s = summarize(runs)
        self.assertEqual(s[1]['requests'], 2)  # the failed request is not counted
        self.assertEqual((s[1]['returned'], s[1]['total_hits'], s[1]['missed']), (150, 450, 300))
        self.assertEqual(s[1]['truncated_requests'], 1)
        self.assertEqual(s[1]['coverage'], 0.333)
        self.assertEqual((s[2]['unmeasured'], s[2]['coverage']), (1, None))  # unmeasured is not 100%
        self.assertEqual(s[3]['requests'], 0)

    def test_bool_total_hits_is_not_a_count(self):
        s = summarize([(1, [{'status': 'success', 'returned': 1, 'total_hits': True}])])
        self.assertEqual((s[1]['measured'], s[1]['unmeasured']), (0, 1))


if __name__ == '__main__':
    unittest.main()
