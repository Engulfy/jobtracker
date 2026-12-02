import unittest

from alert_format import grouped_batches, units


class AlertFormatTests(unittest.TestCase):
    def job(self, company, title, category='Internship', **extra):
        return dict(company=company, title=title, category=category,
                    url='https://example.com/jobs/1', **extra)

    def test_categories_separate_companies_sorted_and_ids_preserved(self):
        items = [('1', self.job('Zebra', 'Software Intern')),
                 ('2', self.job('Alpha', 'Data Intern')),
                 ('3', self.job('Alpha', 'Software Intern')),
                 ('4', self.job('Alpha', 'Graduate Engineer', 'New grad / entry-level'))]
        batches = grouped_batches(items)
        self.assertEqual(len(batches), 2)
        self.assertEqual(batches[0][0], ['2', '3', '1'])
        self.assertEqual(batches[0][1].count('Alpha'), 1)
        self.assertIn('#Intern', batches[0][1])
        self.assertNotIn('Graduate Engineer', batches[0][1])
        self.assertIn('#Grad', batches[1][1])

    def test_split_repeats_category_company_and_preserves_entries(self):
        items = [(str(i), self.job('Example', 'Software Intern ' + str(i) + '😀' * 40)) for i in range(10)]
        batches = grouped_batches(items, limit=400)
        self.assertGreater(len(batches), 1)
        self.assertCountEqual([uid for ids, _ in batches for uid in ids], [str(i) for i in range(10)])
        for _, message in batches:
            self.assertLessEqual(units(message), 400)
            self.assertTrue(message.startswith('INTERNSHIPS\n#Intern\n\nExample'))
            self.assertIn('https://example.com/jobs/1', message)

    def test_attribution_uncertainty_and_reopened_are_kept(self):
        rows = [('1', self.job('A', 'Data Intern', provider='Adzuna', event='Reopened')),
                ('2', self.job('A', 'Software Intern', provider='Web discovery'))]
        message = grouped_batches(rows)[0][1]
        self.assertIn('[Reopened]', message)
        self.assertIn('https://www.adzuna.co.uk/', message)
        self.assertIn('confirm availability', message)


if __name__ == '__main__':
    unittest.main()
