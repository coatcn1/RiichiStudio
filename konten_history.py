"""早期四麻名册与王座半庄交叉核对。只用旧规则窗口，不向后外推任何人的段位。"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import hashlib
from itertools import groupby
import re

from konten_practice import SEATS
from konten_records import FORMAT, LIMIT as MAX_ENTRY, ROOT, games, inventory, rounds, sources

ROSTER_URL = 'https://nekomimi.ws/~nikukyu/jantama/konten.txt'
ROSTER_SHA = 'cee2637a120ea7d319cf0afa1502aab3ff42b469de95c4e38698d7b41f1073f6'
END = date(2021,8,25)
LIMIT = 4
JADE_DIGEST = 'b5c285fd364a6b1111ef252c4b4ec8fd7520d1391645443cf197508043714aea'
JADE_COUNT = 120


def roster(path):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=ROSTER_SHA:
        raise ValueError('历史名册版本不同，须重新核验分区和日期')
    section = data.decode('cp932').split('●')[1]
    if not section.startswith('４人マージャン'):
        raise ValueError('历史名册分区不符')
    previous = set(SEATS)
    for name in ('konten_external.json','konten_holdout.json'):
        previous.update(n for n,d in sources(ROOT/name))
    entries,seen = {},set()
    for line in section.splitlines():
        m = re.match(r'([0-9０-９]+)．(\d{4}/\d\d/\d\d)　([^\t]+)',line)
        if not m:
            continue
        n,day,nick = int(m[1]),datetime.strptime(m[2],'%Y/%m/%d').date(),m[3]
        if n in seen or day>=END:
            raise ValueError('序号重复或超出旧规则窗口')
        seen.add(n)
        # 不做昵称模糊匹配，也不把别名、带说明的条目拆开猜测。排除本项目已用账号。
        if nick in previous or re.search(r'[\s(（、)*?？]',nick):
            continue
        if nick in entries:
            raise ValueError('历史名册重名')
        entries[nick] = (n,day)
    if seen!=set(range(1,109)):
        raise ValueError('四麻历史名册有缺项')
    return entries


def labels(entries,year):
    start = date(year,1,1)
    stop = min(date(year+1,1,1),END)
    for who,(n,day) in entries.items():
        # 日期源的时区不完全相同。排除升段日和次日，并在降段制度启用前再留一天。
        d = start
        while d<stop:
            tag = d.strftime('%y%m%d')
            # 对照组远离升段前最后一段冲分期。未满足两边条件的日期都不取。
            gap = (d-day).days
            if gap>=2 or gap<=-31:
                yield (who,tag), dict(date=tag,name=f'名册 {n:03d}',ordinal=n,
                                      promoted=day.strftime('%y%m%d'),before=gap<0)
            d += timedelta(days=1)


def candidate_tables(archive,year,entries,audit):
    if year not in (2020,2021):
        raise ValueError('只处理升段后仍无降段的旧规则窗口')
    evidence = dict(labels(entries,year))
    groups = groupby(games(archive,year,evidence,audit),lambda r:r[0]['game'])
    for uid,rows in groups:
        matches = list(rows)
        # 同桌只抽一席，不按实战胜负或动作选人。
        meta,events = min(matches,key=lambda x:digest(uid,x[0]['ordinal']))
        audit['extraSeats'] += len(matches)-1
        if complete(events,audit):
            yield meta,events


def digest(*parts):
    return hashlib.sha256(('/'.join(['roster-v1',*map(str,parts)])).encode()).digest()


def select(candidates,limit=LIMIT):
    groups = defaultdict(list)
    unique = set()
    for m in candidates:
        if m['game'] in unique:
            raise ValueError('同一桌重复计入')
        groups[m['ordinal']].append(m)
        unique.add(m['game'])
    chosen = {}
    for ordinal,group in sorted(groups.items()):
        # 每位至多四场且每天至多一场，防止高频牌手决定整个样本。
        days = set()
        for m in sorted(group,key=lambda r:digest('selection',r['game'],ordinal)):
            if m['date'] in days:
                continue
            days.add(m['date'])
            chosen[m['game']] = m
            if len(days)>=limit:
                break
    return chosen


def hanchan(events):
    last = list(rounds(events))[-1]
    if last[0]['bakaze']!='E':
        return True
    points = last[0]['scores'].copy()
    for e in last:
        if e['type']=='reach_accepted':
            points[e['actor']] -= 1000
        if 'deltas' in e:
            points = [a+b for a,b in zip(points,e['deltas'],strict=True)]
    return min(points)<0


def complete(events,audit):
    # 个别存档在弃牌后直接结束。保留排除计数，不猜测结算或只取断档前的手牌。
    try:
        full = hanchan(events)
    except ValueError:
        audit['missingSettlement'] += 1
        return False
    if not full:
        audit['short'] += 1
    return full


def sampled(directory,audit,before=False):
    entries = roster(directory/'konten-index-2021.txt')
    audit['roster'] = len(entries)
    candidates = []
    def stream(counters):
        for y in (2020,2021):
            yield from candidate_tables(directory/f'konten-study-{y}.tar',y,entries,counters)
    # 只保留公开编号和名册序号。冻结样本后重新读牌，绝不靠打牌结果或模型偏好挑场次。
    for m,events in stream(audit):
        candidates.append(m)
    confirmed = {m['ordinal'] for m in candidates if not m['before']}
    eligible = [m for m in candidates if m['ordinal'] in confirmed and m['before']==before]
    choices = select(eligible)
    audit['candidates'] = len(eligible)
    audit['players'] = len({m['ordinal'] for m in choices.values()})
    for m, events in stream(Counter()):
        if m['game'] not in choices:
            continue
        if choices.pop(m['game']) != m:
            raise ValueError('两次读取间座位发生变化')
        if inventory(events):
            raise ValueError('已抽中的牌谱出现牌张矛盾，须复核抽样，不能静默换桌')
        audit['games'] += 1
        yield m,events
    if choices:
        raise ValueError('历史样本缺失')


def control_seat(uid):
    return digest('jade-seat',uid)[0]%4


def jade(directory,audit):
    """随机玉之间只用于检查量尺。每桌先固定座位，禁止按该桌战绩、段位或有无特定打法选人。"""
    import io
    import json
    import tarfile
    from pathlib import Path
    import zstandard
    path=directory/'konten-study-jade-2020.tar'
    with path.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=JADE_DIGEST:
            raise ValueError('玉之间对照档案校验失败')
    skip=set(roster(directory/'konten-index-2021.txt'))|set(SEATS)
    for name in ('konten_external.json','konten_holdout.json'):
        skip.update(n for n,d in sources(ROOT/name))
    z=zstandard.ZstdDecompressor(max_window_size=8*1024*1024)
    by_day=defaultdict(dict)
    with tarfile.open(path,mode='r:') as archive:
        for entry in archive:
            if not entry.isfile():
                continue
            audit['files']+=1
            match=FORMAT.fullmatch(Path(entry.name).name)
            if not match or not match[1].startswith('20') or entry.size>MAX_ENTRY:
                raise ValueError('玉之间档案包含异常条目')
            day=match[1]
            uid=day+'-'+match[2].replace('_','-')
            if uid in by_day[day]:
                raise ValueError('玉之间档案存在重复对局')
            by_day[day][uid]=entry
        audit['days']=len(by_day)
        for day in sorted(by_day,key=lambda d:digest('jade-day',d)):
            for uid in sorted(by_day[day],key=lambda u:digest('jade-table',u)):
                seat=control_seat(uid)
                with archive.extractfile(by_day[day][uid]) as f, z.stream_reader(io.BytesIO(f.read())) as s:
                    raw=s.read(MAX_ENTRY+1)
                if len(raw)>MAX_ENTRY:
                    raise ValueError('玉之间牌谱超过长度限制')
                head,*events=map(json.loads,raw.splitlines())
                names=head.get('names',[])
                if (head['type']!='start_game' or len(names)!=4 or not names[seat] or
                        names[seat] in skip or names.count(names[seat])!=1):
                    audit['excludedSeat']+=1
                    continue
                if (not events or events[-1]['type']!='end_game' or events[0]['type']!='start_kyoku'
                        or not complete(events,audit) or inventory(events)):
                    audit['excludedGame']+=1
                    continue
                # 不输出玉之间对照的昵称，也不把房间类型当作个人段位。
                skip.add(names[seat])
                audit['games']+=1
                yield dict(game=uid,date=day,seat=seat,name='玉之间 '+day),events
                if audit['games']==JADE_COUNT:
                    return
                break
    raise ValueError('独立日期或可用座位不足')
