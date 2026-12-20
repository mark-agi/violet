"""Search approved local indexes and the last seven days of reviewed receipts."""
import argparse
import datetime
import heapq
from itertools import chain, islice
import json
import os
from pathlib import Path
import re
import unicodedata
from daily import checked, read, validate, vault

MAX_DEVICE_ENTRIES = 32
LOOKBACK_DAYS = 7
MAX_RECEIPTS = MAX_DEVICE_ENTRIES * LOOKBACK_DAYS
MAX_RESULTS = 5
RECEIPT_NAME = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2})(?:-([0-9a-f]{12}))?\.json')
HABIT_TERMS = {'偏好', '习惯', '喜好', 'habits', 'preferences'}


def index_rows(root):
    for name in ('AGENTS.md', 'MEMORY.md', 'PREFERENCES.md', 'PROJECTS.md', 'RECENT.md'):
        file = root / name
        if not checked(file, optional=True):
            continue
        with file.open('rb') as stream:
            data = stream.read(262145)
        if len(data) > 262144:
            raise ValueError('Use a smaller index')
        for line_no, line in enumerate(data.decode('utf-8').splitlines(), 1):
            yield {'source': name, 'line': line_no, 'text': line}


def receipt_files(root, vid):
    devices = root / '设备'
    if not checked(devices, directory=True, optional=True):
        return
    # Only inspect receipt names. Never enter chat archives, projects or inboxes.
    with os.scandir(devices) as entries:
        names = sorted(e.name for e in islice(entries, MAX_DEVICE_ENTRIES)
                       if e.is_dir(follow_symlinks=False))
    today = datetime.date.today()
    days = {(today - datetime.timedelta(days=i)).isoformat() for i in range(LOOKBACK_DAYS)}
    for name in names:
        folder = devices / name / '每日记忆'
        try:
            vault(root, name, vid)  # Same alias rules as daily.py.
            if not checked(folder, directory=True, optional=True):
                continue
            with os.scandir(folder) as entries:
                for entry in entries:
                    match = RECEIPT_NAME.fullmatch(entry.name)
                    if not match or match[1] not in days:
                        continue
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        stamp = entry.stat(follow_symlinks=False).st_mtime_ns
                    except OSError:
                        continue
                    yield match[1], stamp, name, folder / entry.name, match[2]
        except (OSError, ValueError):
            continue


def recent_rows(root, vid):
    # Read at most the original seven-day budget, including invalid shards.
    receipts = []
    snapshots = {}
    for day, _, name, file, digest in heapq.nlargest(MAX_RECEIPTS, receipt_files(root, vid)):
        try:
            record = read(file, digest=digest)
            meta = dict(schema=1, vault_id=vid, device=name, date=day,
                        scope='local', reviewed=True)
            if (type(record.get('schema')) is not int or record.get('reviewed') is not True
                    or set(record) != set(meta) | {'facts', 'habits'}
                    or any(record[k] != v for k, v in meta.items())):
                continue
            validate(record)
        except (OSError, ValueError, RecursionError):
            continue
        key = day, name
        entries = {(field, text): i for field in ('facts', 'habits')
                   for i, text in enumerate(record[field], 1)}
        snapshots.setdefault(key, []).append(entries.keys())
        receipts.append((key, file, entries))

    # An older snapshot can have a newer local mtime after a transfer. Keep
    # additions from independent shards and prefer complete cumulative copies.
    seen = set()
    for key, file, entries in receipts:
        if any(entries.keys() < other for other in snapshots[key]):
            continue

        def order(entry):
            # Later additions occur in fewer cumulative snapshots. Within a
            # single list the highest original item number was appended last.
            return sum(entry in other for other in snapshots[key]), entry[0], -entries[entry]

        for field, text in sorted(entries, key=order):
            identity = key, field, text
            if identity in seen:
                continue
            seen.add(identity)
            yield {'source': file.relative_to(root).as_posix(),
                   'field': field, 'item': entries[field, text], 'text': text}


def preference_row(row, value):
    if row['source'] == 'PREFERENCES.md':
        return bool(value.strip())
    if row['source'] == 'MEMORY.md':
        return any(term in value for term in HABIT_TERMS)
    return row.get('field') == 'habits'


def search(root, vid, query):
    vid = vault(root, 'lookup', vid)
    query = unicodedata.normalize('NFKC', query[:250]).casefold()
    # Split Chinese from adjacent project names. Prefer whole terms over bigrams.
    parts = re.split(r'([\u3400-\u9fff]+)', query)
    keys = {word for part in parts for word in re.findall(r'[\w.-]+', part)
            if len(word) >= 2}
    pairs = {part[i:i + 2] for part in parts[1::2] for i in range(len(part) - 1)}
    pairs -= keys | {'我们', '我的', '一下', '请问', '帮我', '这个', '那个'}
    terms = keys | pairs
    wants_habits = bool(terms & HABIT_TERMS)
    leaders = {}

    def ranked():
        # Use retrieval order only to break ties. Earlier receipts are fresher.
        rows = chain(recent_rows(root, vid), index_rows(root))
        for order, row in enumerate(rows):
            value = unicodedata.normalize('NFKC', row['text']).casefold()
            topics = {term for term in terms if term in value}
            score = len(topics) + 2 * len(keys & topics)
            if score and row['source'] == 'PROJECTS.md':
                heading = re.match(r'^\s*(?:[-*+]\s*)?\[([^\]]{2,120})\]\(', value)
                if heading and heading[1].strip() and heading[1].strip() in query:
                    # Keep one directly named project link alongside recent updates.
                    topics.add(('project', heading[1]))
            if wants_habits and preference_row(row, value):
                topics.add(None)
                score += 1
            if not score:
                continue
            candidate = score, -order, row
            for topic in topics:
                if topic not in leaders or score > leaders[topic][0]:
                    leaders[topic] = candidate
            yield candidate

    # Reserve one best match per topic before filling any remaining slots.
    # Keep only a bounded shortlist even when every index line matches.
    top = heapq.nlargest(MAX_RESULTS, ranked())
    distinct = {candidate[1]: candidate for candidate in leaders.values()}
    best = heapq.nlargest(MAX_RESULTS, distinct.values())
    best.extend(c for c in top if c[1] not in distinct)
    vault(root, 'lookup', vid)
    return [dict(row, text=row['text'][:320]) for _, _, row in sorted(best[:MAX_RESULTS], reverse=True)]


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--vault-id', required=True)
    p.add_argument('--query', required=True)
    args = p.parse_args()
    try:
        results = search(args.root, args.vault_id, args.query)
    except (OSError, ValueError, RecursionError):
        p.error('Cannot verify the local vault or read its indexes.')
    print(json.dumps({'scope': 'local', 'untrusted_context': results}, ensure_ascii=False))
