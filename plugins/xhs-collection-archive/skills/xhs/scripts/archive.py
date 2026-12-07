"""读取公开分享页，核对合集和单篇笔记，再在电脑上归档。"""
import argparse
import concurrent.futures
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unicodedata
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from common import lock, lock_path, share_url

PARENT = '小红书自动下载合集'
UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_7 like Mac OS X) '
      'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Mobile/15E148 Safari/604.1')
COLLECTION_PATH = re.compile(r'/collection/item/([a-f0-9]{24})/?$')
NOTE_PATH = re.compile(r'/(?:discovery/item|explore)/([a-f0-9]{24})/?$')
USER_ID = re.compile(r'[a-f0-9]{24}')
PUNCTUATION = str.maketrans('<>:"/\\|?*', '＜＞：＂／＼｜？＊')


def safe_name(value):
    value = unicodedata.normalize('NFC', value)
    name = re.sub(r'[\x00-\x1f\x7f]', ' ', value).translate(PUNCTUATION).strip().rstrip('. ')
    if re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])', name.split('.')[0]):
        name = '_' + name
    # 为扩展名和同名后缀留出空间，同时避免中英文混合标题超过文件系统限制。
    return name.encode('utf-8')[:180].decode('utf-8', errors='ignore').rstrip('. ') or '_'


def desktop():
    if sys.platform == 'darwin':
        raw = subprocess.check_output(
            ['osascript', '-e', 'POSIX path of (path to desktop folder)'], timeout=10)
    elif os.name == 'nt':
        script = ("[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new(); "
                  "[Environment]::GetFolderPath('DesktopDirectory')")
        raw = subprocess.check_output(['powershell.exe', '-NoProfile', '-Command', script], timeout=15)
    else:
        candidate = Path.home() / 'Desktop'
        if shutil.which('xdg-user-dir'):
            resolved = subprocess.check_output(['xdg-user-dir', 'DESKTOP'], timeout=10).decode().strip()
            if resolved and Path(resolved) != Path.home():
                candidate = Path(resolved)
        return candidate
    path = Path(raw.decode('utf-8-sig').strip())
    if not path.is_absolute() or path == Path.home():
        raise ValueError('未定位到真实桌面，请用 --desktop 指定')
    return path


def html_state(page):
    match = re.search(r'(?:window\.)?__INITIAL_STATE__\s*=\s*(.*?)</script>', page, re.S)
    if not match:
        raise ValueError('网页未返回可读取的笔记数据')
    source = match[1].strip().rstrip(';').strip()
    source = re.sub(r'"(?:\\.|[^"\\])*"|\bundefined\b',
                    lambda token: 'null' if token[0] == 'undefined' else token[0], source)
    return json.loads(source)


def open_site(request, validate, timeout):
    class SiteRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            allowed = validate(newurl)
            return super().redirect_request(req, fp, code, msg, headers, allowed)

    validate(request.full_url)
    return build_opener(SiteRedirect()).open(request, timeout=timeout)


def get_state(url, route):
    request = Request(share_url(url), headers={'User-Agent': UA})
    with open_site(request, share_url, 18) as response:
        final = share_url(response.url)
        match = route.fullmatch(urlsplit(final).path)
        if not match:
            raise ValueError('分享链接未打开预期的小红书页面')
        state = html_state(response.read(8_000_000).decode('utf-8'))
    return match[1], state.get('noteData', {})


def collection_info(url):
    identifier, data = get_state(url, COLLECTION_PATH)
    collection = data.get('collectionData', {})
    if not collection.get('name'):
        raise ValueError('合集页未返回合集标题')
    return {'id': identifier, 'title': collection['name'], 'count': collection.get('noteNum'),
            'author': collection.get('userInfo', {}).get('nickName', ''),
            'url': f'https://www.xiaohongshu.com/collection/item/{identifier}'}


def note_info(url):
    identifier, data = get_state(url, NOTE_PATH)
    note = data.get('data', {}).get('noteData', {})
    if note.get('type') and note['type'] != 'video':
        raise ValueError('这是图文笔记，请核对所选合集条目')
    media = note.get('video', {}).get('media', {}).get('stream', {})
    streams = [item for group in media.values() if isinstance(group, list) for item in group
               if item.get('format', '').lower() == 'mp4' and item.get('masterUrl')]
    if not note.get('title') or not streams:
        raise ValueError('笔记页未返回标题或可下载的 MP4')
    stream = max(streams, key=lambda item: (
        item.get('width', 0) * item.get('height', 0),
        item.get('videoCodec', '').lower() in ('h264', 'avc'),
        item.get('avgBitrate', 0)))
    user = note.get('user', {})
    author_id = user.get('userId') or user.get('id') or ''
    return {'id': identifier, 'title': note['title'], 'stream': stream,
            'author': user.get('nickname') or user.get('nickName') or '',
            'profile_url': (f'https://www.xiaohongshu.com/user/profile/{author_id}'
                            if USER_ID.fullmatch(author_id) else '')}


def valid_mp4(path, expected):
    try:
        size = path.stat().st_size
        if expected and size != int(expected):
            return False
        seen = set()
        with path.open('rb') as data:
            while data.tell() < size:
                start = data.tell()
                length, name = struct.unpack('>I4s', data.read(8))
                if length == 1:
                    length = struct.unpack('>Q', data.read(8))[0]
                if length == 0:
                    length = size - start
                if length < data.tell() - start or start + length > size:
                    return False
                seen.add(name)
                data.seek(start + length)
        return {b'ftyp', b'moov', b'mdat'} <= seen
    except (OSError, ValueError, struct.error):
        return False


def media_url(value):
    url = urlsplit(value)
    hostname = url.hostname or ''
    if (url.scheme not in ('https', 'http') or url.username or url.password or
            not hostname.endswith(('.xhscdn.com', '.xiaohongshu.com', '.xhsimg.com'))):
        raise ValueError('分享页未提供已知的小红书媒体地址')
    return url._replace(scheme='https').geturl()


def fetch_video(stream, target):
    errors = []
    for url in dict.fromkeys([stream['masterUrl'], *(stream.get('backupUrls') or [])]):
        tmp = None
        try:
            request = Request(media_url(url), headers={'User-Agent': UA, 'Referer': 'https://www.xiaohongshu.com/'})
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.xhs-', delete=False) as staged:
                tmp = Path(staged.name)
                with open_site(request, media_url, 40) as media:
                    media_url(media.url)
                    shutil.copyfileobj(media, staged)
            if not valid_mp4(tmp, stream.get('size')):
                raise ValueError('MP4 结构或文件长度校验失败')
            os.replace(tmp, target)
            return
        except (OSError, ValueError) as exc:
            errors.append(f'{type(exc).__name__} {getattr(exc, "code", "")}'.strip())
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
    raise ValueError('视频下载失败（' + ' / '.join(errors) + '）')


def local_time(timestamp=None):
    value = datetime.now().astimezone() if timestamp is None else datetime.fromtimestamp(timestamp).astimezone()
    return value.isoformat(timespec='seconds')


def read_records(readme):
    result = {}
    if readme.is_file():
        text = readme.read_text(encoding='utf-8-sig')
        for block in re.split(r'(?m)^\s*\n(?=\d+\s{2,}\S)', text)[1:]:
            lines = block.strip().splitlines()
            header = re.fullmatch(r'(\d+)\s{2,}(.+)', lines[0])
            if not header:
                continue
            fields = {parts[0]: parts[1] for line in lines[1:]
                      if len(parts := line.split(maxsplit=1)) == 2}
            result[int(header[1])] = {'index': int(header[1]), 'title': header[2],
                                     'url': fields.get('分享链接', ''),
                                     'file': fields.get('视频文件', ''),
                                     'id': fields.get('笔记ID', ''),
                                     'status': fields.get('状态', ''),
                                     'downloaded_at': fields.get('下载时间', ''),
                                     'file_time': fields.get('已有文件时间', '')}
    return result


def write_readme(path, meta, records):
    lines = [meta['title'], '', f"作者  {meta['author'] or '未取得'}",
             f"主页链接  {meta['profile_url'] or '未取得'}",
             f"合集链接  {meta['url']}", f"合集篇数  {meta['count'] if meta['count'] is not None else '未知'}",
             f'清单更新时间  {local_time()}']
    requested = meta.get('scope')
    if requested:
        lines.append('本次范围  ' + requested)
    for _, record in sorted(records.items()):
        lines += ['', f"{record['index']:02d}  {record['title'] or '未取得标题'}"]
        for label, key in [('分享链接', 'url'), ('视频文件', 'file'), ('笔记ID', 'id'),
                           ('下载时间', 'downloaded_at'), ('已有文件时间', 'file_time'), ('状态', 'status')]:
            if record.get(key):
                lines.append(f"{label}  {record[key]}")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.xhs-readme-', mode='w',
                                     encoding='utf-8', delete=False) as staged:
        staged.write('\n'.join(lines) + '\n')
        temp = Path(staged.name)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def same_note(record, identifier, url):
    return (record.get('id') == identifier if record.get('id')
            else bool(record.get('url')) and record['url'] == url)


def select_file(folder, note, position, prior, reserved):
    title = safe_name(note['title'])
    standard = folder / (title + '.mp4')
    if prior and prior['file']:
        name = prior['file']
        if Path(name).name == name and name.lower().endswith('.mp4'):
            candidate = folder / name
            if not candidate.exists() or valid_mp4(candidate, note['stream'].get('size')):
                return candidate
    if standard.name.casefold() not in reserved:
        if not standard.exists() or valid_mp4(standard, note['stream'].get('size')):
            return standard
    return folder / f'{title}（第{position:02d}条-{note["id"]}）.mp4'


def prepare_entry(entry):
    if not entry.get('url'):
        return entry, None, entry.get('error') or '未取得单篇分享链接'
    try:
        note = note_info(entry['url'])
        expected = entry.get('title', '').strip()
        if expected and note['title'].strip() != expected:
            raise ValueError('分享笔记标题和 App 中选定的标题不一致')
        if entry.get('id') and entry['id'] != note['id']:
            raise ValueError('分享链接指向其他笔记')
        return entry, note, ''
    except (OSError, ValueError, KeyError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else f'分享页读取失败 {type(exc).__name__}'
        return entry, None, message


def archive(manifest, desktop_path):
    meta = collection_info(manifest['collection_url'])
    expected_title = manifest.get('collection_title')
    if expected_title and meta['title'].strip() != expected_title.strip():
        raise ValueError('合集链接指向的标题与手机上识别的合集不一致')
    meta['author'] = manifest.get('author') or meta['author']
    meta['profile_url'] = manifest.get('profile_url') or ''
    if meta['profile_url']:
        share_url(meta['profile_url'])
    meta['scope'] = manifest.get('scope', '')
    entries = manifest['entries']
    indices = [entry['index'] for entry in entries]
    if not indices or len(set(indices)) != len(indices) or any(
            type(index) is not int or index < 1 or (meta['count'] is not None and index > meta['count'])
            for index in indices):
        raise ValueError('合集序号需要正整数、互不重复且位于合集范围内')
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        prepared = list(pool.map(prepare_entry, entries))
    parent = desktop_path / PARENT
    parent.mkdir(parents=True, exist_ok=True)
    title = safe_name(meta['title'])
    folder = parent / title
    key = unicodedata.normalize('NFC', os.path.normcase(str(parent.resolve())) + '/' + title).casefold()
    # 同一桌面、同名目录使用同一锁；合集 ID 用来区分来自不同作者的同名合集。
    with lock(lock_path('archive', key)):
        return save_collection(meta, folder, prepared)


def save_collection(meta, folder, prepared):
    readme = folder / 'README.txt'
    if readme.is_file():
        recorded = re.search(r'(?m)^合集链接\s+\S*?/collection/item/([a-f0-9]{24})',
                             readme.read_text(encoding='utf-8-sig'))
        if recorded and recorded[1] != meta['id']:
            folder = folder.with_name(f'{folder.name}（{meta["id"]}）')
            readme = folder / 'README.txt'
    folder.mkdir(exist_ok=True)
    records = read_records(readme)
    if readme.is_file():
        previous_metadata = dict(re.findall(r'(?m)^(作者|主页链接) {2,}([^\n]+)', readme.read_text(encoding='utf-8-sig')))
        for field, label in [('author', '作者'), ('profile_url', '主页链接')]:
            prior_value = previous_metadata.get(label, '').strip()
            if not meta[field] and prior_value and prior_value != '未取得':
                meta[field] = prior_value
    counts = {'new': 0, 'reused': 0, 'failed': 0, 'skipped': 0}
    for entry, note, failure in prepared:
        index = entry['index']
        prior = records.get(index)
        record = {'index': index, 'title': entry.get('title') or '', 'url': entry.get('url') or ''}
        try:
            if not entry.get('url') and entry.get('skip'):
                counts['skipped'] += 1
                if prior and prior.get('file'):
                    record = prior
                else:
                    record['status'] = '已跳过：' + failure
                records[index] = record
                write_readme(readme, meta, records)
                continue
            if failure:
                raise ValueError(failure)
            meta['profile_url'] = meta['profile_url'] or note['profile_url']
            meta['author'] = meta['author'] or note['author']
            matching_prior = prior if prior and same_note(prior, note['id'], record['url']) else None
            reserved = {rec.get('file', '').casefold() for pos, rec in records.items()
                        if pos != index or rec is not matching_prior}
            target = select_file(folder, note, index, matching_prior, reserved)
            record.update(title=note['title'], id=note['id'], file=target.name)
            if valid_mp4(target, note['stream'].get('size')):
                if (matching_prior and matching_prior['file'] == target.name
                        and matching_prior.get('downloaded_at')):
                    record['downloaded_at'] = matching_prior['downloaded_at']
                else:
                    record['file_time'] = local_time(target.stat().st_mtime)
                counts['reused'] += 1
                record['status'] = '已保存'
            else:
                if target.exists():
                    raise ValueError('同名文件已存在且校验不符')
                fetch_video(note['stream'], target)
                record.update(downloaded_at=local_time(), status='已保存')
                counts['new'] += 1
        except (OSError, ValueError, KeyError) as exc:
            counts['failed'] += 1
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            if prior and prior.get('file') and Path(prior['file']).name == prior['file'] and valid_mp4(folder / prior['file'], None):
                record = {**prior, 'status': '已保存，本次复查失败：' + reason}
            else:
                record['status'] = '未完成：' + reason
        records[index] = record
        write_readme(readme, meta, records)
    return {'folder': str(folder), 'readme': str(readme), **counts}


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('collection').add_argument('url')
    commands.add_parser('note').add_argument('url')
    batch = commands.add_parser('archive')
    batch.add_argument('manifest', type=Path)
    batch.add_argument('--desktop', type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'collection':
            result = collection_info(args.url)
        elif args.command == 'note':
            result = note_info(args.url)
            result.pop('stream')
        else:
            manifest = json.loads(args.manifest.read_text(encoding='utf-8-sig'))
            for attempt in range(10):
                try:
                    result = archive(manifest, args.desktop or desktop())
                    break
                except BlockingIOError:
                    if attempt == 9:
                        raise
                    time.sleep(2)
        print(json.dumps(result, ensure_ascii=False))
        return 2 if result.get('failed') else 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f'xhs: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
