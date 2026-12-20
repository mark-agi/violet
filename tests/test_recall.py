import datetime
import json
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

    def receipt(self, alias='desk', age=0, **fields):
        day = (self.today - datetime.timedelta(days=age)).isoformat()
        path = self.root / '设备' / alias / '每日记忆' / (day + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        data = dict(schema=1, vault_id=self.vid, device=alias, date=day, scope='local',
                    reviewed=True, facts=['白兔计划'], habits=[])
        data.update(fields)
        path.write_text(json.dumps(data))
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

    def test_window_and_multiple_devices(self):
        self.receipt('old', age=7, facts=['白兔过期'])
        self.receipt('old', age=6, facts=['白兔初稿'])
        self.receipt('new', age=0, facts=['白兔完工'])
        self.receipt('new', age=-1, facts=['白兔未来'])
        self.assertEqual([r['text'] for r in search(self.root, self.vid, '白兔')],
                         ['白兔完工', '白兔初稿'])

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
