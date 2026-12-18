import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import overture_places as places
import public_indexes
from website_leads import website_leads


PROFILE = dict(candidate_id='one', name='Valley Community Centre (VCC)', address='12 Main Street',
               coords=[66, -150], state='AK', official_url=None)


def sample_at(lat, lon, name='Valley Community Center', *, broad=False, updates=None, profiles=None):
    """One synthetic, single-point Parquet row group. No network or optional wheels."""
    row = dict(id='12345678-1234-1234-1234-123456789abc', bbox=dict(xmin=lon, ymin=lat),
               operating_status='open', websites=['https://example.org/'],
               addresses=[dict(country='US', region='AK', freeform='12 Main St')])
    row.update(updates or {})
    group = Mock(num_rows=1)
    group.column.side_effect = [SimpleNamespace(statistics=SimpleNamespace(
        min=value - int(broad), max=value + int(broad), has_min_max=True)) for value in (lon, lat)]
    parquet = Mock()
    file = parquet.ParquetFile.return_value
    file.schema.column.side_effect = [SimpleNamespace(path=key) for key in ('bbox.xmin', 'bbox.ymin')]
    file.metadata.num_columns = 2
    file.metadata.num_row_groups = 1
    file.metadata.row_group.return_value = group
    labels, data = Mock(), Mock()
    labels.to_pylist.return_value = [dict(names=dict(primary=name))]
    data.slice.return_value.to_pylist.return_value = [row]
    file.read_row_group.side_effect = [labels, data]
    modules = {'pyarrow': SimpleNamespace(parquet=parquet), 'pyarrow.parquet': parquet}
    with patch.dict('sys.modules', modules), patch.object(places, 'files', return_value=[object()]):
        return list(places.sample(profiles or [PROFILE], 1, object()))


class OvertureSelection(TestCase):
    def test_only_nearby_alias_matches_use_the_reader_budget(self):
        distant = dict(PROFILE, candidate_id='other', coords=[66.5, -150])
        rows = sample_at(66, -150, broad=True, profiles=[PROFILE, distant])
        self.assertEqual([row['candidate_id'] for row in rows], ['one'])

    def test_large_groups_do_not_fill_the_daily_sample_with_unrelated_sites(self):
        # Overlap of a group with a search window does not qualify every row.
        self.assertEqual(sample_at(66.2, -150, 'Local Mosque', broad=True), [])
        self.assertEqual(len(sample_at(66.003, -150, 'Local Mosque', broad=True)), 1)
        self.assertEqual(sample_at(66.003, -150.007, 'Local Mosque', broad=True), [])

    def test_mirrors_and_overfull_lists_do_not_create_uncontested_leads(self):
        self.assertEqual(sample_at(66, -150, updates={'sources':[{'dataset':'Prayers Connect'}]}), [])
        many = sample_at(66, -150, updates={'websites':['https://example.org/'] * 5 +
                                               ['https://different.org/']})
        other, = sample_at(66, -150)
        self.assertEqual(website_leads([PROFILE], [other, *many]), {'one': None})
        self.assertEqual(website_leads([PROFILE], [*many, other]), {'one': None})
        self.assertLessEqual(len(many), 2)
        repeats = sample_at(66, -150, updates={'websites':['https://example.org/', 'https://www.example.org/'] * 3})
        self.assertEqual(website_leads([PROFILE], repeats)['one']['url'], 'https://example.org/')

    def test_partial_daily_reads_rotate_every_group_to_the_front(self):
        self.assertEqual(list(places.group_order(0, 1)), [])
        for size in [1, 17, 34, 51, 67, 170]:
            orders = [list(places.group_order(size, day)) for day in range(size)]
            self.assertEqual({order[0] for order in orders}, set(range(size)))
            for order in orders:
                self.assertEqual(len(order), min(36, size))
                self.assertEqual(len(set(order)), len(order))

    def test_full_campus_range_still_needs_both_name_and_street(self):
        for lat, lon in [(66.003, -150), (66, -150.007)]:
            with self.subTest(lat=lat, lon=lon):
                lead, = sample_at(lat, lon)
                self.assertEqual(website_leads([PROFILE], [lead])['one']['url'], 'https://example.org/')
                for change in [dict(address=''), dict(address='13 Main St'), dict(state='WA')]:
                    self.assertEqual(website_leads([PROFILE], [dict(lead, **change)]), {})
        self.assertEqual(sample_at(66.004, -150), [])
        self.assertEqual(sample_at(66, -150.008), [])
        # A rectangular group overlap cannot bypass the actual radial limit.
        self.assertEqual(website_leads([PROFILE], sample_at(66.003, -150.007)), {})

    def test_aliases_do_not_nominate_another_tenant_or_override_conflicts(self):
        other = dict(PROFILE, candidate_id='two', name='Another Center')
        lead, = sample_at(66, -150)
        self.assertEqual(set(website_leads([PROFILE, other], [lead])), {'one'})
        conflict = dict(lead, official_url='https://other.org/')
        self.assertEqual(website_leads([PROFILE], [lead, conflict]), {'one': None})
        for name in ('Valley Community', 'VCC', 'Valley Community Center Pharmacy', None):
            self.assertEqual(sample_at(66, -150, name), [])
        # Keep the existing keyword and exact nearby street route.
        self.assertIn('one', website_leads([PROFILE], sample_at(66, -150, 'Another Masjid')))

    def test_only_unresolved_public_identity_fields_reach_isolated_reader(self):
        batch = [PROFILE, dict(PROFILE, coords=None), dict(PROFILE, official_url='https://known.org/')]
        with patch.dict('os.environ', RUNNER_TEMP='/runner'), patch.object(public_indexes.Path, 'is_dir',
                return_value=True), patch.object(public_indexes.subprocess, 'run') as run:
            run.return_value.stdout = b'[]'
            self.assertEqual(public_indexes.overture(batch), [])
            args = run.call_args.kwargs
            self.assertEqual(json.loads(args['input']), [
                {key: PROFILE[key] for key in ('candidate_id', 'coords', 'name')}])
            self.assertEqual(args['env'], {'PYTHONPATH': '/runner/overture-reader'})
            self.assertEqual(args['timeout'], 120)
            self.assertEqual(public_indexes.overture(batch[1:]), [])
            run.assert_called_once()
