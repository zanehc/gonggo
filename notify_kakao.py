# -*- coding: utf-8 -*-
"""새 강사 모집공고를 Mac 카카오톡으로 보낸다.

조회 페이지에 올라간 docs/data.js 를 읽어 처음 보는 공고만 골라, Mac 카카오톡
앱에서 KAKAO_ROOM_NAME 과 정확히 같은 이름의 방(예: 친구와의 1:1 방)으로
보낸다. 카카오톡 조작은 kmsg(macOS 손쉬운 사용 API)가 한다.

  python3 notify_kakao.py --check                  카카오톡과 대상 방 점검
  python3 notify_kakao.py --dry-run                보낼 내용만 출력(상태 저장 없음)
  python3 notify_kakao.py                          새 공고가 있으면 보낸다
  python3 notify_kakao.py --room "HC 방"           보낼 방 이름 저장(보내지 않음)
  python3 notify_kakao.py --install                로그인 시 자동 실행(30분마다) 등록
  python3 notify_kakao.py --uninstall              자동 실행 해제

받는 사람은 HC 한 명이다. KAKAO_ROOM_NAME 에는 HC와의 1:1 방 이름을 적는다.
다른 봇이 쓰는 테스트 방("테스트")으로는 시험 메시지도 보내지 않도록 막아 두었다.

  python3 notify_kakao.py --test                   시험 메시지 1건 보내기(소유자 허락 뒤에만)

처음 실행하면 지금 올라와 있는 공고를 "이미 본 공고"로 저장만 하고 보내지 않는다.
한 번 보낸(또는 보내려고 시도한) 공고는 다시 보내지 않는다. 표준 라이브러리만 사용.
"""
import argparse
import copy
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

KST = dt.timezone(dt.timedelta(hours=9))
APP_DIR = Path.home() / "Library" / "Application Support" / "GongGo" / "kakao-notify"
DEFAULT_ENV = APP_DIR / "kakao-notify.env"
LABEL = "com.zanehc.gonggo.kakao-notify"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG_PATH = Path.home() / "Library" / "Logs" / "gonggo-kakao-notify.log"

CAT_LABELS = {"zh": "중국어·다문화", "after": "방과후·돌봄", "etc": "기타"}
TITLE_MAX = 60
FRESH_DAYS = 7           # 이보다 오래전에 등록된 공고는 처음 보더라도 보내지 않는다
SEEN_KEEP_DAYS = 400
# 보내면 안 되는 방. ddkkbot/KRC 릴레이의 테스트 방이다. 설정으로 더할 수는 있어도 뺄 수는 없다.
BLOCKED_ROOMS = ("테스트",)


def log(msg):
    print(f"{dt.datetime.now(KST):%Y-%m-%d %H:%M:%S}  {msg}", flush=True)


# ── 설정 ──────────────────────────────────────────────────────────────────────
def load_env_file(path):
    """KEY=VALUE 파일을 읽는다. 셸 확장이나 명령 실행은 하지 않는다."""
    for n, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise RuntimeError(f"{path}:{n}: KEY=VALUE 형식이 아닙니다.")
        key, value = (x.strip() for x in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise RuntimeError(f"{path}:{n}: 환경변수 이름이 올바르지 않습니다.")
        os.environ.setdefault(key, value)


def truthy(v):
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


class Config:
    def __init__(self, env=os.environ):
        self.room = env.get("KAKAO_ROOM_NAME", "").strip()
        self.kmsg = env.get("KMSG_BIN", "").strip() or shutil.which("kmsg") or ""
        self.data_url = env.get("GONGGO_DATA_URL", "").strip() or "https://zanehc.github.io/gonggo/data.js"
        self.page_url = env.get("GONGGO_PAGE_URL", "").strip() or "https://zanehc.github.io/gonggo/"
        self.cats = [c.strip() for c in (env.get("GONGGO_NOTIFY_CATS") or "zh,after").split(",") if c.strip()]
        self.state_path = Path(env.get("GONGGO_NOTIFY_STATE", "").strip() or APP_DIR / "state.json").expanduser()
        self.quiet = parse_quiet(env.get("GONGGO_NOTIFY_QUIET", "22-7"))
        self.per_message = max(1, int(env.get("GONGGO_NOTIFY_PER_MESSAGE", "") or 5))
        self.dry_run = truthy(env.get("GONGGO_NOTIFY_DRY_RUN"))
        extra = [r.strip() for r in (env.get("GONGGO_BLOCKED_ROOMS") or "").split(",") if r.strip()]
        self.blocked = set(BLOCKED_ROOMS) | set(extra)

    def require_kakao(self):
        missing = [n for n, v in (("KAKAO_ROOM_NAME", self.room), ("KMSG_BIN", self.kmsg)) if not v]
        if missing:
            raise RuntimeError("필수 설정 누락: " + ", ".join(missing))
        check_room(self.room, self.blocked)
        if not Path(self.kmsg).is_file():
            raise RuntimeError(f"kmsg 실행 파일을 찾을 수 없습니다: {self.kmsg} (brew install channprj/tap/kmsg)")


def check_room(room, blocked=BLOCKED_ROOMS):
    if room.strip() in set(blocked) | set(BLOCKED_ROOMS):
        raise RuntimeError(f"'{room}' 방으로는 보내지 않습니다(보내면 안 되는 방). "
                           "KAKAO_ROOM_NAME 에 HC와의 1:1 방 이름을 적어 주세요.")


def parse_quiet(raw):
    """'22-7' → (22, 7). 빈 값이나 'off' 면 조용한 시간 없음."""
    raw = (raw or "").strip().lower()
    if not raw or raw in ("0", "off", "none"):
        return None
    m = re.fullmatch(r"(\d{1,2})\s*-\s*(\d{1,2})", raw)
    if not m:
        raise RuntimeError("GONGGO_NOTIFY_QUIET 는 '22-7' 처럼 시작시-끝시 로 적습니다.")
    return int(m[1]) % 24, int(m[2]) % 24


def in_quiet(quiet, hour):
    if not quiet:
        return False
    start, end = quiet
    return start <= hour < end if start < end else (hour >= start or hour < end)


# ── 공고 자료 ────────────────────────────────────────────────────────────────
def parse_data_js(text):
    m = re.search(r"window\.DATA\s*=\s*(\{.*\})\s*;?\s*$", text, re.S)
    if not m:
        raise RuntimeError("data.js 형식이 아닙니다.")
    data = json.loads(m[1])
    if not isinstance(data.get("items"), list):
        raise RuntimeError("data.js 에 items 목록이 없습니다.")
    return data


def load_data(source):
    if re.match(r"https?://", source):
        # GitHub Pages 캐시를 피하려고 매번 다른 쿼리를 붙인다.
        url = source + ("&" if "?" in source else "?") + f"t={int(time.time())}"
        req = urllib.request.Request(url, headers={"User-Agent": "gonggo-kakao-notify", "Cache-Control": "no-cache"})
        last = None
        for i in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return parse_data_js(r.read().decode("utf-8"))
            except (OSError, ValueError) as e:
                last = e
                time.sleep(2 + 3 * i)
        raise RuntimeError(f"공고 자료를 받지 못했습니다: {last}")
    return parse_data_js(Path(source).read_text(encoding="utf-8"))


# ── 보낸 기록 ────────────────────────────────────────────────────────────────
def load_state(path):
    try:
        st = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    st.setdefault("seen", {})
    st.setdefault("attempting", [])
    st.setdefault("sent", [])
    return st


def save_state(path, st):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, path)


def prune_seen(st, today):
    cutoff = (today - dt.timedelta(days=SEEN_KEEP_DAYS)).isoformat()
    st["seen"] = {k: v for k, v in st["seen"].items() if v >= cutoff}
    st["sent"] = st["sent"][-100:]


# ── 메시지 ───────────────────────────────────────────────────────────────────
def compact_url(url):
    """카톡 사이트 미리보기 카드가 붙지 않도록 https:// 를 뺀다(KRC 카톡 릴레이와 같은 방식)."""
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        return url
    return p.netloc + p.path + (f"?{p.query}" if p.query else "") + (f"#{p.fragment}" if p.fragment else "")


def due_label(due):
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", due or "")
    return f"마감 {int(m[2])}/{int(m[3])}" if m else "마감일 미기재(공고 확인)"


def short_title(title):
    title = " ".join((title or "").split())
    return title if len(title) <= TITLE_MAX else title[: TITLE_MAX - 1].rstrip() + "…"


def sort_key(it, cats):
    rank = cats.index(it.get("cat")) if it.get("cat") in cats else len(cats)
    return rank, it.get("due") or "9999-99-99", it.get("id", "")


def format_messages(items, cfg):
    """새 공고 목록을 카톡 메시지 여러 개로 나눈다(메시지 하나에 최대 per_message 건)."""
    items = sorted(items, key=lambda it: sort_key(it, cfg.cats))
    chunks = [items[i:i + cfg.per_message] for i in range(0, len(items), cfg.per_message)]
    out = []
    for n, chunk in enumerate(chunks, 1):
        head = f"[나주 강사 공고] 새 공고 {len(items)}건"
        if len(chunks) > 1:
            head += f" ({n}/{len(chunks)})"
        lines = [head]
        for it in chunk:
            cat = CAT_LABELS.get(it.get("cat"), it.get("cat") or "")
            org = it.get("org") or it.get("src") or ""
            lines += ["", f"■ {short_title(it.get('title'))}",
                      " · ".join(x for x in (cat, org, due_label(it.get("due"))) if x),
                      compact_url(it.get("url") or "")]
        lines += ["", f"전체 보기: {compact_url(cfg.page_url)}"]
        out.append(("\n".join(lines), [it["id"] for it in chunk]))
    return out


def pick_new(data, st, cfg, today):
    """처음 보는 공고 중 보낼 것과 조용히 넘길 것(분류 밖·마감 지남)을 가른다."""
    send, skip = [], []
    week_ago = (today - dt.timedelta(days=FRESH_DAYS)).isoformat()
    for it in data["items"]:
        iid = it.get("id")
        if not iid or iid in st["seen"]:
            continue
        due = it.get("due") or ""
        # 수집처가 늘어 예전 공고가 처음 보이는 경우를 막으려고 최근 등록분만 보낸다.
        fresh = (it.get("reg") or "") >= week_ago
        if it.get("cat") in cfg.cats and fresh and not (due and due < today.isoformat()):
            send.append(it)
        else:
            skip.append(it)
    return send, skip


# ── 카카오톡(kmsg) ───────────────────────────────────────────────────────────
class Kmsg:
    def __init__(self, cfg):
        self.cfg = cfg

    def _run(self, args, timeout):
        return subprocess.run([self.cfg.kmsg, *args], check=True, capture_output=True, text=True, timeout=timeout)

    def ready(self):
        """카카오톡 상태와, 이름이 정확히 같은 방이 하나뿐인지 확인한다."""
        self._run(["status"], 15)
        out = self._run(["chats", "--json", "--limit", "100", "--keep-window"], 30).stdout
        matches = [c for c in (json.loads(out).get("chats") or []) if c.get("title") == self.cfg.room]
        if not matches:
            raise RuntimeError("최근 채팅 목록에서 KAKAO_ROOM_NAME 과 같은 방을 찾지 못했습니다. "
                               "Mac 카카오톡에서 그 방을 한 번 열어 주세요.")
        if len(matches) > 1:
            raise RuntimeError("같은 이름의 방이 여러 개라 안전하게 고를 수 없습니다.")

    def send(self, message):
        check_room(self.cfg.room, self.cfg.blocked)      # 마지막 안전장치
        self._run(["send", self.cfg.room, message, "--deep-recovery", "--keep-window"], 90)


def error_text(e):
    if isinstance(e, subprocess.CalledProcessError):
        e = (e.stderr or e.stdout or str(e)).strip()
    return " ".join(str(e).split())[:500]


# ── 실행 ──────────────────────────────────────────────────────────────────────
def run(cfg, data_source, kmsg, now=None, dry_run=False):
    """한 번 확인하고 보낸다. 반환값은 종료 코드."""
    now = now or dt.datetime.now(KST)
    today = now.date()
    stamp = now.strftime("%Y-%m-%d %H:%M")
    st = load_state(cfg.state_path)

    if st is None:
        data = load_data(data_source)
        st = {"seen": {it["id"]: today.isoformat() for it in data["items"] if it.get("id")},
              "attempting": [], "sent": [], "baseline_at": stamp}
        if dry_run:
            log(f"[미리보기] 처음 실행이라 지금 공고 {len(st['seen'])}건을 기준선으로 저장할 예정입니다(보내지 않음).")
            return 0
        save_state(cfg.state_path, st)
        log(f"처음 실행: 지금 공고 {len(st['seen'])}건을 기준선으로 저장했습니다. 이후 새 공고만 보냅니다.")
        return 0

    if st["attempting"]:
        # 지난번 전송 도중 끊겼다. 실제로 갔는지 알 수 없으니 다시 보내지 않는다.
        log(f"경고: 지난 전송 결과가 불확실해 다시 보내지 않습니다: {', '.join(st['attempting'])}")
        for iid in st["attempting"]:
            st["seen"].setdefault(iid, today.isoformat())
        st["attempting"] = []
        if not dry_run:
            save_state(cfg.state_path, st)

    if in_quiet(cfg.quiet, now.hour) and not dry_run:
        return 0                       # 밤에는 울리지 않는다. 다음 실행에서 보낸다.

    data = load_data(data_source)
    send, skip = pick_new(data, st, cfg, today)
    for it in skip:
        st["seen"][it["id"]] = today.isoformat()
    messages = format_messages(send, cfg) if send else []

    if dry_run:
        log(f"[미리보기] 새 공고 {len(send)}건 보낼 예정, {len(skip)}건은 분류 밖이거나 마감이 지나 넘김.")
        for text, _ in messages:
            print("-" * 40 + "\n" + text)
        return 0

    if not send:
        prune_seen(st, today)
        st["last_run"] = stamp
        save_state(cfg.state_path, st)
        log(f"새로 보낼 공고 없음 (넘긴 새 글 {len(skip)}건, 자료 갱신 {data.get('updated', '?')})")
        return 0

    try:
        kmsg.ready()
    except (subprocess.SubprocessError, RuntimeError, ValueError, OSError) as e:
        save_state(cfg.state_path, st)          # 넘긴 글만 기록, 보낼 글은 다음 실행에서 다시 시도
        log(f"카카오톡 점검 실패, 다음 실행에서 다시 시도: {error_text(e)}")
        return 1

    code = 0
    for text, ids in messages:
        st["attempting"] = ids
        save_state(cfg.state_path, st)
        try:
            kmsg.send(text)
            log(f"보냄: {', '.join(ids)}")
            st["sent"].append({"at": stamp, "ids": ids})
        except (subprocess.SubprocessError, OSError) as e:
            # 전송을 시작한 뒤의 실패는 실제로 갔는지 알 수 없어 다시 보내지 않는다(KRC 릴레이와 같은 원칙).
            log(f"전송 실패(결과 불확실, 다시 보내지 않음): {', '.join(ids)} - {error_text(e)}")
            code = 1
        for iid in ids:
            st["seen"][iid] = today.isoformat()
        st["attempting"] = []
        save_state(cfg.state_path, st)
    prune_seen(st, today)
    st["last_run"] = stamp
    save_state(cfg.state_path, st)
    return code


def test_message(cfg, data):
    """설치 확인용 시험 메시지. 보낸 기록(state)은 건드리지 않는다."""
    today = dt.datetime.now(KST).date().isoformat()
    picks = [it for it in data["items"] if it.get("cat") in cfg.cats
             and not (it.get("due") and it["due"] < today)][:1]
    one = copy.copy(cfg)
    one.per_message = 1
    body = format_messages(picks, one)[0][0].split("\n", 1)[1] if picks else ""
    return ("[나주 강사 공고] 알림 시험입니다. 앞으로 새 공고가 올라오면 이렇게 보내 드립니다.\n"
            "(아래는 이미 올라와 있는 공고 예시입니다)\n" + body).rstrip() if body else \
        f"[나주 강사 공고] 알림 시험입니다. 전체 보기: {compact_url(cfg.page_url)}"


# ── 자동 실행 등록 (launchd) ──────────────────────────────────────────────────
PLIST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>{label}</string>
	<key>ProgramArguments</key>
	<array>
		<string>{python}</string>
		<string>{script}</string>
		<string>--env-file</string>
		<string>{env}</string>
	</array>
	<key>StartInterval</key>
	<integer>1800</integer>
	<key>RunAtLoad</key>
	<true/>
	<key>ProcessType</key>
	<string>Interactive</string>
	<key>EnvironmentVariables</key>
	<dict>
		<key>PATH</key>
		<string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
		<key>LANG</key>
		<string>ko_KR.UTF-8</string>
		<key>PYTHONIOENCODING</key>
		<string>utf-8</string>
	</dict>
	<key>StandardOutPath</key>
	<string>{log}</string>
	<key>StandardErrorPath</key>
	<string>{log}</string>
</dict>
</plist>
"""


def xml_escape(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def write_room(env_path, room):
    check_room(room)
    env_path = Path(env_path)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    lines = [ln for ln in lines if not ln.strip().startswith("KAKAO_ROOM_NAME=")]
    lines.insert(0, f"KAKAO_ROOM_NAME={room}")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    env_path.chmod(0o600)


def install(env_path, room):
    if sys.platform != "darwin":
        raise RuntimeError("자동 실행 등록은 macOS 에서만 됩니다.")
    env_path = Path(env_path).expanduser().resolve()
    if room:
        write_room(env_path, room)
    if not env_path.is_file():
        raise RuntimeError(f"설정 파일이 없습니다: {env_path}  (--room \"방 이름\" 을 함께 주세요)")
    load_env_file(env_path)
    Config().require_kakao()
    APP_DIR.mkdir(parents=True, exist_ok=True)
    # 작업 폴더가 바뀌거나 지워져도 돌도록 스크립트를 앱 폴더에 복사해 둔다.
    script = APP_DIR / "notify_kakao.py"
    shutil.copy2(Path(__file__).resolve(), script)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_text(PLIST_TEMPLATE.format(
        label=LABEL, python=xml_escape(os.path.realpath(sys.executable)), script=xml_escape(script),
        env=xml_escape(env_path), log=xml_escape(LOG_PATH)), encoding="utf-8")
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)
    subprocess.run(["launchctl", "bootstrap", domain, str(PLIST)], check=True)
    print(f"등록 완료: {LABEL} (30분마다, 로그 {LOG_PATH})")


def uninstall():
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    PLIST.unlink(missing_ok=True)
    print(f"해제 완료: {LABEL}  (보낸 기록은 {APP_DIR} 에 남아 있습니다)")


def main(argv=None):
    ap = argparse.ArgumentParser(description="새 강사 모집공고를 Mac 카카오톡으로 보낸다")
    ap.add_argument("--env-file", help=f"KEY=VALUE 설정 파일 (기본: {DEFAULT_ENV})")
    ap.add_argument("--data", help="data.js 주소나 파일 경로 (기본: GONGGO_DATA_URL)")
    ap.add_argument("--check", action="store_true", help="카카오톡과 대상 방만 점검")
    ap.add_argument("--test", action="store_true", help="시험 메시지 1건 보내기(보낸 기록은 그대로)")
    ap.add_argument("--dry-run", action="store_true", help="보낼 내용만 출력, 보내지도 저장하지도 않음")
    ap.add_argument("--install", action="store_true", help="launchd 자동 실행 등록")
    ap.add_argument("--room", help="보낼 카카오톡 방 이름(HC와의 1:1 방)을 설정 파일에 저장")
    ap.add_argument("--uninstall", action="store_true", help="launchd 자동 실행 해제")
    args = ap.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    env_path = Path(args.env_file).expanduser() if args.env_file else DEFAULT_ENV
    try:
        if args.uninstall:
            uninstall()
            return 0
        if args.install:
            install(env_path, args.room)
            return 0
        if args.room:
            write_room(env_path, args.room)
            print(f"방 이름을 저장했습니다: {env_path}  (자동 실행은 --install 로 등록)")
            return 0
        if args.env_file or env_path.is_file():
            load_env_file(env_path)
        cfg = Config()
        if args.dry_run:
            cfg.dry_run = True
        kmsg = Kmsg(cfg)
        if args.check:
            cfg.require_kakao()
            kmsg.ready()
            log("점검 완료: 카카오톡 정상, 대상 방 1개 확인")
            return 0
        if args.test:
            msg = test_message(cfg, load_data(args.data or cfg.data_url))
            if cfg.dry_run:
                print(msg)
                return 0
            cfg.require_kakao()
            kmsg.ready()
            kmsg.send(msg)
            log("시험 메시지를 보냈습니다.")
            return 0
        if not cfg.dry_run:
            cfg.require_kakao()
        cfg.state_path.parent.mkdir(parents=True, exist_ok=True)
        with open(cfg.state_path.with_name("notify.lock"), "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log("이미 실행 중이라 이번 실행은 건너뜁니다.")
                return 0
            return run(cfg, args.data or cfg.data_url, kmsg, dry_run=cfg.dry_run)
    except (RuntimeError, subprocess.SubprocessError, OSError, ValueError) as e:
        log(f"오류: {error_text(e)}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
