import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'violet/scripts'))
import daily
import recall
from recall import search


class TestSearch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / 'home'
        self.root.mkdir()
        self.vid = str(uuid.uuid4())
        self.today = datetime.date.today()
        (self.root / 'VIOLET_HOME.json').write_text(json.dumps({'schema': 1, 'vault_id': self.vid}))
        (self.root / 'AGENTS.md').write_text('example')
        (self.root / 'MEMORY.md').write_text('Launch\nPROJECT 示例\n', encoding='utf-8')

    def receipt(self, alias='desk', age=0, shard=False, **fields):
        day = (self.today - datetime.timedelta(days=age)).isoformat()
        path = self.root / '设备' / alias / '每日记忆' / (day + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        data = dict(schema=1, vault_id=self.vid, device=alias, date=day, scope='local',
                    reviewed=True, facts=['白兔计划'], habits=[])
        data.update(fields)
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode() + b'\n'
        if shard:
            path = path.with_name(day + '-' + hashlib.sha256(raw).hexdigest()[:12] + '.json')
        path.write_bytes(raw)
        return path

    def test_lookup(self):
        (self.root / 'private.md').write_text('PROJECT sensitive')
        self.assertEqual(search(self.root, self.vid, 'project 示例'), [
            {'source': 'MEMORY.md', 'line': 2, 'text': 'PROJECT 示例'}])
        self.assertEqual(search(self.root, self.vid, 'nothing'), [])
        with self.assertRaises(ValueError):
            search(self.root, str(uuid.uuid4()), 'project')
        if sys.platform != 'win32':
            (self.root / 'PROJECTS.md').symlink_to(self.root / 'private.md')
            with self.assertRaises(ValueError):
                search(self.root, self.vid, 'project')

    def test_handoff_from_daily(self):
        day = self.today.isoformat() + '.json'
        source = self.root / '设备' / 'old-desk' / '待归档' / day
        source.parent.mkdir(parents=True)
        source.write_text(json.dumps(dict(reviewed=True, facts=['白兔项目已验收。'],
                                          habits=['交接时写明版本号。'])))
        self.assertEqual(search(self.root, self.vid, '白兔'), [])
        daily.journal(self.root, 'old-desk', self.vid)
        self.assertEqual(search(self.root, self.vid, '请接上白兔项目'), [
            {'source': '设备/old-desk/每日记忆/' + day, 'field': 'facts', 'item': 1,
             'text': '白兔项目已验收。'}])
        hits = search(self.root, self.vid, 'Violet，换电脑了，把项目接上，定时记住我们的偏好')
        self.assertEqual({r['text'] for r in hits}, {'白兔项目已验收。', '交接时写明版本号。'})
        self.assertEqual(search(self.root, self.vid, '帮我接上ＰＲＯＪＥＣＴ进度')[0]['line'], 2)

    def test_named_project_entry_survives_competing_receipts(self):
        self.receipt(facts=['Amber Field log ' + str(i) for i in range(8)])
        (self.root / 'PROJECTS.md').write_text(
            'Notes on Amber Field\n- [Amber Field](project) Project record\n',
            encoding='utf-8')
        hits = search(self.root, self.vid, '请接手 AMBER Field')
        self.assertEqual(len(hits), 5)
        self.assertEqual(hits[0]['text'], 'Amber Field log 7')
        self.assertIn('- [Amber Field](project) Project record', [r['text'] for r in hits])

    def test_window_and_multiple_devices(self):
        self.receipt('old', age=7, facts=['白兔过期'])
        self.receipt('old', age=6, facts=['白兔初稿'])
        self.receipt('new', age=0, facts=['白兔完工'])
        self.receipt('new', age=-1, facts=['白兔未来'])
        self.assertEqual([r['text'] for r in search(self.root, self.vid, '白兔')],
                         ['白兔完工', '白兔初稿'])

    def test_handoff_under_index_pressure(self):
        (self.root / 'PROJECTS.md').write_text(
            '\n'.join('项目待复核' + str(i) for i in range(10)), encoding='utf-8')
        self.receipt(age=1, facts=['项目昨天试印'])
        self.receipt(facts=['项目今天交付'], habits=['排版采用双栏'])
        hits = search(self.root, self.vid, 'Violet，换电脑后接上项目，排版怎么记')
        self.assertEqual([r['text'] for r in hits[:3]],
                         ['项目今天交付', '排版采用双栏', '项目昨天试印'])
        self.assertEqual(len(hits), 5)
        self.assertEqual(search(self.root, self.vid, '项目')[0]['text'], '项目今天交付')

    def test_topics_and_durable_preferences(self):
        (self.root / 'PROJECTS.md').write_text(
            '\n'.join('样例项目进度' + str(i) for i in range(10)), encoding='utf-8')
        (self.root / 'MEMORY.md').write_text('长期习惯：插图用双色。\n', encoding='utf-8')
        self.receipt(age=7, shard=True, facts=[], habits=['旧样例不用双色'])
        self.receipt(facts=['样例项目进度已核验'])
        hits = search(self.root, self.vid, '样例项目进度，偏好')
        self.assertEqual(hits[0]['text'], '样例项目进度已核验')
        self.assertEqual(len(hits), 5)
        self.assertIn('长期习惯：插图用双色。', [row['text'] for row in hits])
        self.assertEqual([r['source'] for r in search(self.root, self.vid, '双色')], ['MEMORY.md'])

    def test_cumulative_shards_and_legacy_merge(self):
        initial = ['样例初稿'] + ['样例批次' + str(i) for i in range(6)]
        old = self.receipt(shard=True, facts=initial, habits=['样例用蓝色'])
        latest = self.receipt(shard=True, facts=initial + ['样例定稿'], habits=['样例用蓝色'])
        legacy = self.receipt(facts=initial, habits=['样例用蓝色'])
        for file, stamp in ((legacy, 12), (old, 11), (latest, 10)):
            # Copies may arrive out of order on the new host.
            os.utime(file, (stamp, stamp))
        hits = search(self.root, self.vid, '样例')
        self.assertEqual(hits[0]['text'], '样例定稿')
        self.assertEqual(hits[0]['item'], len(initial) + 1)
        self.assertTrue(hits[0]['source'].endswith(latest.name))
        self.assertEqual(len(search(self.root, self.vid, '蓝色')), 1)
        self.assertEqual(len(search(self.root, self.vid, '初稿')), 1)
        self.receipt(shard=True, facts=initial + ['样例定稿'], habits=['样例用蓝色', '样例用双色'])
        self.assertEqual(search(self.root, self.vid, '样例')[0]['text'], '样例用双色')

    def test_overlapping_independent_shards(self):
        old = self.receipt(shard=True, facts=['样例共同', '样例纸张'])
        new = self.receipt(shard=True, facts=['样例共同', '样例颜料'])
        os.utime(old, (10, 10))
        os.utime(new, (11, 11))
        hits = search(self.root, self.vid, '样例')
        self.assertEqual([row['text'] for row in hits], ['样例颜料', '样例共同', '样例纸张'])
        self.assertTrue(hits[1]['source'].endswith(new.name))

    def test_preferences_index(self):
        path = self.root / 'PREFERENCES.md'
        path.write_text('排版采用双栏。\n', encoding='utf-8')
        for query in ('排版', '偏好', 'preferences'):
            self.assertEqual(search(self.root, self.vid, query),
                             [{'source': path.name, 'line': 1, 'text': '排版采用双栏。'}])
        self.assertEqual(search(self.root, self.vid, '白兔'), [])
        path.write_bytes(b'a' * 262145)
        with self.assertRaises(ValueError):
            search(self.root, self.vid, '排版')

    def test_digest_uses_original_bytes(self):
        file = self.receipt(shard=True)
        digest = hashlib.sha256(file.read_bytes()).hexdigest()[:12]
        self.assertEqual(daily.read(file, digest=digest), daily.read(file))
        file.write_bytes(file.read_bytes().rstrip())
        with self.assertRaises(ValueError):
            daily.read(file, digest=digest)
        self.assertEqual(search(self.root, self.vid, '白兔'), [])

    def test_shard_validation(self):
        bad = self.receipt(shard=True, facts=['样例初版'])
        bad.write_bytes(bad.read_bytes().replace('初版'.encode(), '终版'.encode()))
        self.receipt(shard=True, reviewed=False, facts=['样例未审阅'])
        self.receipt(shard=True, vault_id=str(uuid.uuid4()), facts=['样例其他库'])
        self.receipt(shard=True, device='other', facts=['样例其他设备'])
        self.receipt(shard=True, age=-1, facts=['样例未来'])
        raw = self.receipt(shard=True, age=8, facts=['样例过期']).read_bytes()
        folder = bad.parent
        for suffix in ('a' * 11, 'a' * 13, 'g' * 12, 'other'):
            (folder / (self.today.isoformat() + '-' + suffix + '.json')).write_bytes(raw)
        with mock.patch.object(recall, 'read', wraps=daily.read) as read:
            self.assertEqual(search(self.root, self.vid, '样例'), [])
            self.assertEqual(read.call_count, 4)

    def test_many_same_day_shards_have_a_read_limit(self):
        for i in range(12):
            file = self.receipt(shard=True, facts=['样例版本' + str(i)])
            os.utime(file, (i + 1, i + 1))
        with mock.patch.object(recall, 'MAX_RECEIPTS', 6), \
                mock.patch.object(recall, 'read', wraps=daily.read) as read:
            hits = search(self.root, self.vid, '样例')
            self.assertEqual([r['text'] for r in hits], ['样例版本' + str(i) for i in range(11, 6, -1)])
            self.assertEqual(read.call_count, 6)

    def test_reject_wrong_metadata_and_unreviewed_content(self):
        for fields in (dict(vault_id=str(uuid.uuid4())), dict(device='other'),
                       dict(date='2000-01-01'), dict(scope='remote'), dict(schema=True),
                       dict(reviewed=1), dict(reviewed=False), dict(extra=True),
                       dict(habits=['密码']), dict(habits=['abc'] * 13)):
            with self.subTest(fields=fields):
                self.receipt(**fields)
                self.assertEqual(search(self.root, self.vid, '白兔'), [])
        path = self.receipt()
        duplicate = '{"reviewed":false,' + path.read_text()[1:]
        for raw in ('{', 'a' * 32769, duplicate):
            path.write_text(raw)
            self.assertEqual(search(self.root, self.vid, '白兔'), [])

    def test_no_links_or_alias_redirects(self):
        if sys.platform != 'win32':
            self.receipt('aux')
        self.receipt('invalid alias')
        self.assertEqual(search(self.root, self.vid, '白兔'), [])
        for alias, level in (('dev', 2), ('folder', 1), ('file', 0)):
            path = self.receipt(alias)
            for _ in range(level):
                path = path.parent
            elsewhere = self.root.parent / alias
            path.rename(elsewhere)
            try:
                path.symlink_to(elsewhere, target_is_directory=bool(level))
            except OSError:
                self.skipTest('Symlinks unavailable')
        self.assertEqual(search(self.root, self.vid, '白兔'), [])

    def test_scan_and_result_limits(self):
        for i in range(recall.MAX_DEVICE_ENTRIES + 3):
            self.receipt('device-' + str(i))
        with mock.patch.object(recall, 'read', wraps=daily.read) as read:
            self.assertEqual(len(search(self.root, self.vid, '白兔')), 5)
            self.assertLessEqual(read.call_count, recall.MAX_DEVICE_ENTRIES * 7)
