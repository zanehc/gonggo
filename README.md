# 나주 강사 모집공고 수집

나주 관내 학교와 인근 기관의 강사 모집공고를 하루 세 번 수집해 모바일 페이지로 보여 줍니다.

- 조회 페이지: https://zanehc.github.io/gonggo/
- 수집 실행: `python collect.py` (Python 3.9 이상, 추가 설치 없음)
- 자동 실행: 이 PC의 작업 스케줄러 `GonggoCollect`가 `run.ps1`을 매일 07:40, 12:40, 17:40에 실행합니다. 교육청 사이트가 해외 접속을 막아 GitHub Actions에서는 수집할 수 없습니다.
- 실행 기록: `run.log`
- 휴대폰 알림: 추천 분류에 새 공고가 생기면 ntfy 앱으로 알립니다. 구독 주제는 `notify_topic.txt`에 있고 저장소에는 올리지 않습니다. 이 파일을 지우면 알림이 꺼집니다.
- 카카오톡 알림: 이 Mac에서 `notify_kakao.py`가 30분마다 조회 페이지의 자료를 읽어, 새 공고가 있으면 HC에게 카카오톡(1:1 방)으로 보냅니다. 아래 "카카오톡 알림" 참고.

## 수집처

| 수집처 | 범위 |
| --- | --- |
| 전남광주통합특별시교육청 채용정보 | 지역 "나주" 전체, 그리고 전 지역에서 중국어·다문화 등 키워드에 걸린 인근 지역 공고 |
| 나주시청 채용정보 | 전체 |
| 가족센터 채용공고 | 전남광주 권역 중 나주·광주·화순·영암·함평·무안 센터 |

## 분류

제목과 과목의 키워드로 자동 분류합니다. 규칙은 `collect.py` 위쪽의 `RE_ZH`, `RE_AFTER`, `RE_LICENSE`, `RE_RESULT`에 있습니다.

- 중국어·다문화: 중국어, 다문화, 이중언어, 통번역 등
- 방과후·돌봄: 방과후, 돌봄, 늘봄, 외부강사 등 (교원자격이 필요한 공고는 제외)
- 기타: 그 밖의 공고. 페이지에서 "기타"를 눌러야 보입니다.

합격자 발표나 심사 결과 글은 저장하지 않습니다. 등록 후 120일이 지난 공고는 빠집니다.

## 카카오톡 알림

받는 사람은 HC 한 명입니다. KRC 발주공고 카톡 릴레이(`com.krcglobal.kakao-relay`)의 구조만 참고했습니다. 항상 켜진 Mac의 카카오톡 앱을 [kmsg](https://github.com/channprj/kmsg)(macOS 손쉬운 사용 API)로 조작해, `KAKAO_ROOM_NAME`과 이름이 정확히 일치하는 방 하나(HC와의 1:1 방)로 보냅니다. 카카오 API 키나 토큰은 쓰지 않습니다.

- 그 릴레이가 쓰는 테스트 방(`테스트`)으로는 시험 메시지도 보내지 않습니다. 코드에서 막혀 있고, `GONGGO_BLOCKED_ROOMS`로 막을 방을 더할 수 있습니다.
- 자료: https://zanehc.github.io/gonggo/data.js (수집 PC가 올린 것). 수집과 알림이 다른 컴퓨터여도 됩니다.
- 새 공고만: 처음 실행하면 그때 올라와 있는 공고를 기준선으로 저장만 하고 보내지 않습니다. 이후 처음 보는 공고만 한 번 보냅니다. 새 공고가 없으면 아무것도 보내지 않습니다.
- 보내는 공고: 중국어·다문화, 방과후·돌봄 (기타는 보내지 않음. 마감이 지났거나 등록한 지 7일이 넘은 공고도 제외). `GONGGO_NOTIFY_CATS`로 바꿉니다.
- 메시지: 제목, 분류·기관·마감일, 공고 링크, 조회 페이지. 링크는 카톡 미리보기 카드가 붙지 않도록 `https://`를 뺍니다(KRC 릴레이와 같음). 한 메시지에 최대 5건.
- 밤 22시~7시에는 보내지 않고 다음 실행으로 미룹니다.
- 전송 도중 실패하면 실제로 갔는지 알 수 없으므로 다시 보내지 않고 로그에 남깁니다. 카카오톡이 꺼져 있는 등 전송 전에 막히면 다음 실행에서 다시 시도합니다.
- 보낸 기록: `~/Library/Application Support/GongGo/kakao-notify/state.json`, 로그: `~/Library/Logs/gonggo-kakao-notify.log`
- 설정 파일: `~/Library/Application Support/GongGo/kakao-notify/kakao-notify.env` (저장소에 넣지 않음, 예시는 `kakao-notify.env.example`)

설치 (Mac). 3번까지는 아무것도 보내지 않습니다.

```bash
# 1. 준비: 손쉬운 사용 권한과 카카오톡 로그인 확인, HC와의 1:1 방을 Mac 카카오톡에서 한 번 열어 둔다
brew install channprj/tap/kmsg && kmsg status
# 2. 방 이름 저장(최근 채팅 목록에 보이는 이름 그대로)과 미리보기
python3 notify_kakao.py --room "HC 방 이름"
python3 notify_kakao.py --dry-run          # 보낼 내용 미리보기
python3 notify_kakao.py --test --dry-run   # 시험 메시지 미리보기
# 3. 점검: 카카오톡 상태와, 그 이름의 방이 정확히 하나인지
python3 notify_kakao.py --check
# 4. 시험 전송: HC에게 시험 메시지 1건 (소유자 허락 뒤에만)
python3 notify_kakao.py --test
# 5. 자동 실행 등록(30분마다). 첫 실행은 지금 공고를 기준선으로 저장만 하고, 그 뒤 새 공고부터 보낸다
python3 notify_kakao.py --install
```

해제: `python3 notify_kakao.py --uninstall`. 시험: `python3 -m unittest discover -s tests`
