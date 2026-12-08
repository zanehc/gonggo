# -*- coding: utf-8 -*-
"""나주 관내 강사 모집공고 수집기.

수집처
  1) 전남광주통합특별시교육청 채용정보 게시판 - 지역 '나주' 전체
  2) 같은 게시판 - 전 지역 키워드 검색(중국어·다문화·이중언어 등), 나주 인근만 남김
  3) 나주시청 채용정보 게시판
  4) 가족센터 채용공고 게시판 - 전남광주 권역 중 나주 인근 센터

결과는 docs/data.js 에 저장한다(index.html 이 읽음). 표준 라이브러리만 사용.
추천 분류(중국어·다문화, 방과후·돌봄)에 새 공고가 생기면 ntfy 로 휴대폰 알림을 보낸다.
"""
import datetime as dt
import html
import json
import os
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request

KST = dt.timezone(dt.timedelta(hours=9))
NOW = dt.datetime.now(KST)
TODAY = NOW.date()
KEEP_DAYS = 120          # 등록일 기준 보관 기간
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "docs", "data.js")
SEEN = os.path.join(HERE, "seen.json")            # 이미 알린 공고 id (저장소에 올리지 않음)
TOPIC_FILE = os.path.join(HERE, "notify_topic.txt")  # ntfy 구독 주제 (저장소에 올리지 않음)
PAGE = "https://zanehc.github.io/gonggo/"
CAT_NAME = {"zh": "중국어·다문화 中文·多文化", "after": "방과후·돌봄 课后·托管"}

JGE = "https://www.jge.go.kr/jgemain/na/ntt/"
JGE_PARAMS = dict(mi=2102, bbsId=1103)
NAJU_REGION = "9"
CITY = "https://www.naju.go.kr/www/administration/notice/recruit_news_new"
FAMILY = "https://www.familynet.or.kr/web/lay1/bbs/S1T299C416/A/15/"
FAMILY_AREA = "A016"     # 전남광주 권역

# 중국어 능력이 직접 쓰이는 공고를 찾는 검색어
ZH_SEARCH = ["중국어", "중국", "다문화", "이중언어", "이주배경", "통번역", "통역", "원어민", "한국어학급"]
# 키워드 검색 결과 중 통근 가능한 지역만 남긴다
NEAR = ("나주", "광주", "화순", "영암", "함평", "무안", "전남 전체", "전남서부권")

RE_ZH = re.compile(r"중국어|중국|다문화|이중언어|이주배경|결혼이민|통번역|통역|원어민|한국어학급|한국어강사|한국어 강사|한국어교육")
RE_AFTER = re.compile(r"방과후|방과 후|돌봄|늘봄|외부강사|외부 강사|개인위탁|특성화|프로그램 ?강사|놀이샘|캠프|동아리 ?강사|강사 ?모집|강사 ?공모")
RE_LICENSE = re.compile(r"기간제 ?교|시간강사|시간 강사|시간제 ?강사|계약제 ?교원|교사 ?채용|교사 ?임용|교원 ?채용|교원 ?임용|보결")
RE_RESULT = re.compile(r"합격|결과 ?공고|결과 ?발표|결과 ?안내|선정 ?결과|심사 ?결과|전형 ?결과|결과\s*(\(.*\))?$|취소 ?공고|면접 ?(시험)? ?(일정|안내)")

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE


def fetch(url, data=None, tries=3):
    body = urllib.parse.urlencode(data).encode() if data else None
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=body, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                              "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
                "Accept-Language": "ko-KR,ko;q=0.9",
            })
            with urllib.request.urlopen(req, timeout=40, context=_ctx) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception as e:  # 네트워크 오류는 잠시 뒤 재시도
            last = e
            time.sleep(2 + 3 * i)
    raise RuntimeError(f"요청 실패: {url} ({last})")


def text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_date(s):
    m = re.search(r"(20\d{2})[./-](\d{1,2})[./-](\d{1,2})", s or "")
    if not m:
        return ""
    try:
        return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
    except ValueError:
        return ""


def classify(title, subject=""):
    s = f"{title} {subject}"
    lic = bool(RE_LICENSE.search(s))
    if RE_ZH.search(s):
        cat = "zh"
    elif RE_AFTER.search(s) and not lic:
        cat = "after"
    else:
        cat = "etc"
    return cat, lic, bool(RE_RESULT.search(title))


def jge_list(region="all", stype="sj", keyword="", page=1):
    data = dict(JGE_PARAMS, currPage=page, listCo=50, searchCate1="all", searchCate5="all",
                searchCate6=region, searchCateType="plural", cateTye1="ADIT_COL1",
                cateTye5="ADIT_COL5", cateTye6="ADIT_COL6", searchType=stype, searchValue=keyword)
    h = fetch(JGE + "selectNttList.do", data)
    if "<tbody" not in h:
        raise RuntimeError("교육청 게시판 구조가 바뀌었거나 접속이 차단되었습니다.")
    tbody = h[h.find("<tbody"):h.find("</tbody>")]
    items = []
    for tr in re.findall(r"<tr.*?</tr>", tbody, re.S):
        m = re.search(r'data-id="(\d+)"', tr)
        tds = [text(x) for x in re.findall(r"<td.*?</td>", tr, re.S)]
        if not m or len(tds) < 7:
            continue
        # 번호 | 제목 | 과목 | 기관명 | 작성자 | 등록일 | 마감일 | 조회
        title = tds[1]
        rm = re.match(r"\[([^\]]+)\]\s*(.*)", title)
        region_name, title = (rm[1], rm[2]) if rm else ("", title)
        items.append(dict(
            id="jge-" + m[1], src="교육청", region=region_name, title=title,
            subject=tds[2], org=tds[3], reg=parse_date(tds[5]), due=parse_date(tds[6]),
            url=f"{JGE}selectNttInfo.do?mi={JGE_PARAMS['mi']}&bbsId={JGE_PARAMS['bbsId']}&nttSn={m[1]}",
        ))
    return items


def collect_jge(cutoff):
    out = {}
    # 1) 나주 지역 전체
    for page in range(1, 8):
        rows = jge_list(region=NAJU_REGION, page=page)
        for it in rows:
            out[it["id"]] = it
        if len(rows) < 50 or (rows[-1]["reg"] and rows[-1]["reg"] < cutoff):
            break
    n_naju = len(out)
    if n_naju == 0:
        raise RuntimeError("나주 지역 공고가 0건입니다. 게시판 구조 변경 가능성.")
    # 2) 전 지역 키워드 검색 (제목 + 과목)
    for kw in ZH_SEARCH:
        for stype in ("sj", "ADIT_COL2"):
            for it in jge_list(stype=stype, keyword=kw):
                if it["id"] in out:
                    continue
                if any(it["region"].startswith(n) for n in NEAR):
                    it["kw"] = True
                    out[it["id"]] = it
            time.sleep(0.3)
    print(f"교육청: 나주 {n_naju}건 + 인근 키워드 {len(out) - n_naju}건")
    return list(out.values())


def collect_city(cutoff):
    out = []
    for page in range(1, 6):
        h = fetch(f"{CITY}?page={page}")
        tbody = h[h.find("<tbody"):h.find("</tbody>")]
        rows = re.findall(r"<tr.*?</tr>", tbody, re.S)
        last_reg = ""
        for tr in rows:
            m = re.search(r"idx=(\d+)", tr)
            a = re.search(r"<a [^>]*idx=\d+[^>]*>(.*?)</a>", tr, re.S)
            dates = re.findall(r"<td[^>]*>\s*(20\d{2}-\d{2}-\d{2})\s*</td>", tr)
            if not m or not a or not dates:
                continue
            last_reg = parse_date(dates[0])
            out.append(dict(
                id="city-" + m[1], src="나주시청", region="나주", title=text(a[1]),
                subject="", org="나주시청", reg=last_reg, due="",
                url=f"{CITY}?idx={m[1]}&mode=view",
            ))
        if len(rows) < 15 or (last_reg and last_reg < cutoff):
            break
    # 목록에서 제목이 잘린 글은 상세 페이지에서 전체 제목을 가져온다
    for it in out:
        if it["title"].endswith("..") and it["reg"] >= cutoff:
            try:
                m = re.search(r'property="og:title" content="([^"]*)"', fetch(it["url"]))
                if m:
                    it["title"] = text(m[1]).rsplit("|", 1)[0].strip() or it["title"]
            except RuntimeError:
                pass
            time.sleep(0.2)
    print(f"나주시청: {len(out)}건")
    return out


def collect_family(cutoff):
    out = []
    for page in range(1, 7):
        h = fetch(f"{FAMILY}list.do?area={FAMILY_AREA}&rows=30&cpage={page}")
        tbody = h[h.find("<tbody"):h.find("</tbody>")]
        rows = re.findall(r"<tr.*?</tr>", tbody, re.S)
        last_reg = ""
        for tr in rows:
            m = re.search(r"showRecruitView_center\('(\d+)'", tr)
            a = re.search(r"<a [^>]*>(.*?)</a>", tr, re.S)
            c = re.search(r"지역센터</b>\s*<span>(.*?)</span>", tr, re.S)
            d = re.search(r"작성일</b>\s*<span>(.*?)</span>", tr, re.S)
            if not (m and a and c and d):
                continue
            last_reg = parse_date(d[1])
            center = text(c[1]).split(">")[-1].strip()      # 예: 나주시, 광주북구
            if not any(center.startswith(n) for n in NEAR):
                continue
            out.append(dict(
                id="fam-" + m[1], src="가족센터", region=re.sub(r"[시군]$", "", center),
                title=text(a[1]), subject="", org=center + "가족센터", reg=last_reg, due="",
                url=f"{FAMILY}view.do?article_seq={m[1]}",
            ))
        if len(rows) < 30 or (last_reg and last_reg < cutoff):
            break
        time.sleep(0.3)
    print(f"가족센터: 인근 {len(out)}건")
    return out


def push(topic, title, message, click):
    body = json.dumps(dict(topic=topic, title=title, message=message, click=click,
                           tags=["school"]), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request("https://ntfy.sh/", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()


def notify(result):
    """추천 분류의 새 공고를 알린다. 보내는 데 성공한 것만 '알림 완료'로 기록한다."""
    if not os.path.exists(TOPIC_FILE):
        return
    topic = open(TOPIC_FILE, encoding="utf-8").read().strip()
    rec = [it for it in result if it["cat"] in CAT_NAME]
    first_run = not os.path.exists(SEEN)
    seen = set() if first_run else set(json.load(open(SEEN, encoding="utf-8")))
    week_ago = (TODAY - dt.timedelta(days=7)).isoformat()
    fresh = [it for it in rec if it["id"] not in seen and it["reg"] >= week_ago
             and (not it["due"] or it["due"] >= TODAY.isoformat())]
    done = {it["id"] for it in rec} - {it["id"] for it in fresh}
    if first_run:
        done |= {it["id"] for it in fresh}     # 첫 실행은 기존 공고를 알리지 않는다
        fresh = []
    try:
        for it in fresh[:5]:
            lines = [it["org"] + (" · " + it["subject"] if it["subject"] else ""),
                     "마감 截止 " + it["due"] if it["due"] else "마감일은 원문 확인"]
            if it["lic"]:
                lines.append("교원자격 필요 需教师资格证")
            push(topic, f"[{CAT_NAME[it['cat']]}] {it['title']}", chr(10).join(lines), it["url"])
            done.add(it["id"])
        if len(fresh) > 5:
            push(topic, f"새 공고 {len(fresh) - 5}건 더 있음 还有{len(fresh) - 5}条新公告",
                 "목록에서 확인하세요.", PAGE)
            done |= {it["id"] for it in fresh[5:]}
    except Exception as e:                     # 알림 실패는 다음 실행에서 다시 시도
        print("경고: 알림 전송 실패", e, file=sys.stderr)
    with open(SEEN, "w", encoding="utf-8") as f:
        json.dump(sorted(done), f)
    print(f"알림 {len(fresh)}건" + (" (첫 실행: 기존 공고는 알리지 않음)" if first_run else ""))


def main():
    cutoff = (TODAY - dt.timedelta(days=KEEP_DAYS)).isoformat()
    errors = []
    items = collect_jge(cutoff)          # 핵심 수집처: 실패하면 전체 실패
    for name, fn in (("나주시청", collect_city), ("가족센터", collect_family)):
        try:
            items += fn(cutoff)
        except RuntimeError as e:    # 보조 수집처 실패는 경고만 남기고 계속
            errors.append(f"{name} 수집 실패")
            print("경고:", e, file=sys.stderr)

    result = []
    for it in items:
        if not it["reg"] or it["reg"] < cutoff:
            continue
        cat, lic, res = classify(it["title"], it["subject"])
        if res:
            continue                     # 합격자 발표 등은 제외
        if it.pop("kw", False) and cat != "zh":
            continue
        it.update(cat=cat, lic=lic)
        result.append(it)
    result.sort(key=lambda x: (x["reg"], x["id"]), reverse=True)

    payload = dict(updated=NOW.strftime("%Y-%m-%d %H:%M"), errors=errors, items=result)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("window.DATA = ")
        json.dump(payload, f, ensure_ascii=False, indent=0, separators=(",", ":"))
        f.write(";\n")
    notify(result)
    by = {}
    for it in result:
        by[it["cat"]] = by.get(it["cat"], 0) + 1
    print(f"저장 {len(result)}건 (중국어·다문화 {by.get('zh', 0)}, 방과후·돌봄 {by.get('after', 0)}, 기타 {by.get('etc', 0)})")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    main()
