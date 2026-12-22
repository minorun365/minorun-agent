"""表示の時間帯（日本時間かラスベガス時間）で区切る集計期間と、その期間を保持するURLの値。"""
import datetime as dt

JST = dt.timezone(dt.timedelta(hours=9))


class _LasVegas(dt.tzinfo):
    """ラスベガス（米国太平洋時間）。Lambda には tzdata が無いので、米国の夏時間の決まりを直接持つ。
    夏時間は3月の第2日曜 2:00 から11月の第1日曜 2:00 まで（UTC では 10:00 と 9:00）。"""

    @staticmethod
    def _sunday(year, month, nth):
        first = dt.datetime(year, month, 1)
        return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))

    def _dst_wall(self, wall):
        # 11月の 1:00〜2:00 は2回来る。1回目（fold=0）を夏時間、2回目（fold=1）を標準時とする
        start = self._sunday(wall.year, 3, 2).replace(hour=2)
        end = self._sunday(wall.year, 11, 1).replace(hour=2)
        w = wall.replace(tzinfo=None, fold=0)
        if end - dt.timedelta(hours=1) <= w < end:
            return not wall.fold
        return start <= w < end

    def utcoffset(self, d):
        return dt.timedelta(hours=-7 if self._dst_wall(d) else -8)

    def dst(self, d):
        return dt.timedelta(hours=1 if self._dst_wall(d) else 0)

    def tzname(self, d):
        return "PDT" if self._dst_wall(d) else "PST"

    def fromutc(self, d):
        u = d.replace(tzinfo=None)
        start = self._sunday(u.year, 3, 2).replace(hour=10)
        end = self._sunday(u.year, 11, 1).replace(hour=9)
        dst = start <= u < end
        wall = u + dt.timedelta(hours=-7 if dst else -8)
        second = not dst and end <= u < end + dt.timedelta(hours=1)
        return wall.replace(tzinfo=self, fold=1 if second else 0)


LAS_VEGAS = _LasVegas()
ZONES = {"jp": ("日本時間", JST), "lv": ("ラスベガス時間", LAS_VEGAS)}
_current = ["jp"]


def use(name):
    """この呼び出しで表示に使う時間帯を決める（Lambda は1つの実行環境で1件ずつ処理する）。"""
    _current[0] = name if name in ZONES else "jp"


def zone_key():
    return _current[0]


def zone():
    return ZONES[_current[0]][1]


def zone_label():
    return ZONES[_current[0]][0]


def bounds(value, now, since):
    mode, _, anchor = (value or '').partition(':')
    if mode not in ('week', 'month', 'all'):
        mode, anchor = 'day', value
    try:
        start = dt.date.fromisoformat(anchor) if anchor else now.date()
    except (ValueError, TypeError):
        start = now.date()
    start = min(start, now.date())
    start = dt.datetime.combine(start, dt.time(), zone())
    if mode == 'all':
        return mode, since.astimezone(zone()), now
    if mode == 'week':
        start -= dt.timedelta(days=start.weekday())
        end = start + dt.timedelta(days=7)
    elif mode == 'month':
        start = start.replace(day=1)
        end = (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    else:
        end = start + dt.timedelta(days=1)
    return mode, start, min(end, now)


def key(mode, start, now):
    if mode == 'all':
        return 'all'
    current = bounds(mode + ':' if mode != 'day' else None, now, start)[1]
    anchor = '' if start.date() == current.date() else start.date().isoformat()
    return anchor if mode == 'day' else mode + ':' + anchor


def date_label(value):
    return f'{value.year}/{value.month}/{value.day}（{"月火水木金土日"[value.weekday()]}）'


def label(mode, start, end):
    if mode == 'day':
        return date_label(start)
    last = end - dt.timedelta(microseconds=1) if end > start else start
    return ('全期間 · ' if mode == 'all' else '') + date_label(start) + '〜' + date_label(last)


def shift(mode, start, step):
    if mode == 'month':
        index = start.year * 12 + start.month - 1 + step
        return start.replace(year=index // 12, month=index % 12 + 1, day=1)
    return start + dt.timedelta(days=step * (7 if mode == 'week' else 1))


def short_label(mode, start, end):
    """上部の切り替え欄に出す短い表示。月は「2026年10月」、週は終わりの年を省く。"""
    if mode == 'month':
        return f'{start.year}年{start.month}月'
    if mode == 'week':
        last = end - dt.timedelta(microseconds=1) if end > start else start
        w = "月火水木金土日"
        tail = f'{last.month}/{last.day}（{w[last.weekday()]}）'
        return f'{start.year}/{start.month}/{start.day}（{w[start.weekday()]}）〜{tail}'
    return label(mode, start, end)
