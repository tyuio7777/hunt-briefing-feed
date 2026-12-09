# 브리핑 쇼츠 서버 적용

이 패키지의 루트는 `tyuio7777/hunt-briefing-feed` 저장소 루트다. Android 앱 프로젝트에 복사할 파일은 앱 패치 ZIP에 따로 들어 있다.

## 첫 적용

1. 서버 ZIP을 저장소 루트에 풀고 아래 파일을 `main`에 반영한다. `.github/workflows/briefing-shorts.yml`도 포함한다. `shorts/latest.json`은 첫 수집 성공 시 워크플로가 생성한다. 같은 이름의 기존 파일이나 `briefing-shorts` 릴리스 태그가 다른 용도라면 먼저 용도를 확인한다.
2. Google Cloud에서 YouTube Data API v3를 활성화한 프로젝트의 서버 키를 GitHub 저장소의 **Settings → Secrets and variables → Actions**에 `WEB_DATA_API_KEY`라는 Repository secret으로 등록한다. 기존 운영에서 같은 이름을 쓴 경우 이 저장소의 Actions에도 제공되는지 확인한다. 키는 YouTube Data API v3에만 사용할 수 있도록 제한한다.
3. Actions에서 이 워크플로에 `contents: write`를 허용한다. 저장소 규칙상 Actions의 `main` 쓰기와 전용 릴리스의 자산 추가·제거가 가능해야 한다. GitHub의 보호 규칙 때문에 업데이트가 거부되면 실행 로그에서 첫 거부를 확인한다.
4. **Actions → Briefing Shorts metadata → Run workflow**를 실행한다. 완료 후 `shorts/latest.json`의 `asset`을 전용 프리릴리스에서 내려받아 SHA-256이 `sha256`과 일치하는지 확인한다. `videos` 배열의 채널 ID·게시시각·개수도 확인한다. 기본 운영은 매시 32분 UTC(한국시간도 매시 32분)이며 GitHub Actions 사정에 따라 지연될 수 있다.
5. 앱 패치 적용 후 메인 옵션에서 **브리핑 쇼츠**를 켠다. 서버의 새 목록은 다음 조회 시 반영된다.

### 배포 파일

- `.github/workflows/briefing-shorts.yml`은 이 기능 전용 시간표와 수동 실행 진입점을 정의한다.
- `shorts/config.json`의 `limit`은 각 채널의 수집 개수다. 기본 3+3, 채널별 0~6, 합계 최대 6개를 허용한다.
- `tools/briefing_shorts/collect.py`는 후보 수집, 영상 검증, 정렬 및 캐시 병합을 담당한다.
- `tools/briefing_shorts/publish.py`는 전용 프리릴리스 자산 발행, SHA-256 재검증, 포인터 교체 및 이전 자산 정리를 담당한다.
- `tools/briefing_shorts/test_collect.py`, `test_publish.py`에는 테스트가 있다.

## 수집과 예외 처리

| 구분 | 정책 |
|---|---|
| 출처 | 개인 `@croissant79` / `UCCiKARVi99iDAYbuSP29s9g`, 공식 `@huntshowdown` / `UCd-9pZ4Vcmsjw5TsPKWrigw`. 처음 수집할 때 `channels.list(forHandle)`로 핸들과 고정 ID를 대조하고, 이후에도 모든 후보의 영상 소유 채널을 검증한다. |
| Shorts 판정 | YouTube가 제공하는 채널별 **Short videos** Atom에서 실제 `rel="alternate"`가 해당 영상의 `/shorts/{id}`인 항목을 채택한다. 이 특수 목록의 ID 형식은 공개 Data API의 보장된 계약이 아니다. 접근 오류 시 일반 채널 Atom의 명시적 Shorts 링크만 사용한다. 검증된 Shorts 목록의 최신 15개가 조건을 충족하지 못하면 동일한 목록의 멤버십을 `playlistItems.list`로 추가 확인한다(최대 5페이지). 일반 영상 주소나 영상 길이만으로 분류하지 않는다. |
| 공식 기존 자료 | 기존 `channel/youtube/catalog.json`의 소유 채널과 철회 목록을 재사용한다. 최근 확인된 공개·삽입 가능 VOD가 기존 카탈로그에 명시적인 Shorts URL로 들어 있을 때만 후보로 재사용한다. 이 자료만으로 확정할 수 없는 시청 등급 등은 Data API에서 재확인한다. |
| 최종 허용 | `videos.list`로 공개·처리 완료·삽입 가능·방송 이력 없음·한국 시청 가능·연령 제한 없음·아동용 아님을 확인한다. 아동용 지정 또는 해당 표시 누락은 제외한다. 개인 채널에서는 제목·설명·태그 중 Hunt: Showdown 또는 헌트 쇼다운을 식별할 수 있는 자료만 채택한다. 분류가 애매한 개인 영상은 적게 표시될 수 있다. |
| 개수와 정렬 | 게시시각 기준으로 채널별 정렬하고 영상 ID로 중복을 제거한다. 정상 응답에서 삭제·비공개·삽입 차단이 확인된 영상은 즉시 제외한다. |
| 지연·장애 | 채널별 실패는 다른 채널의 갱신을 막지 않는다. Atom 장애라도 가능하면 이전 항목의 현재 공개 상태를 API로 재검증한다. API 할당량·통신 장애 시 마지막 유효 목록을 검증 시점부터 최대 7일간 사용하며 실패로 만료시각을 연장하지 않는다. 검증 완료 전 첫 실행이 전부 실패하면 공개 포인터를 만들지 않는다. 일부 실패 시 가능한 결과를 보존한 뒤 Actions 결과로 오류를 알린다. |
| API 비용 | 보통 Atom 2회와 채널별 묶음 `videos.list` 1회씩이다. 최초 핸들 검증과 부족한 채널의 과거 목록 탐색에는 추가 요청이 있다. 유료 모델·전사·분석 호출은 없다. 내용이 같으면 약 20시간 동안 검증시각만을 위한 재게시를 생략한다. |
| 노출과 보존 | Git의 `shorts/latest.json`에는 데이터 위치·해시·시각만 들어간다. 실제 제목과 영상 메타데이터는 `briefing-shorts` 태그의 별도 프리릴리스 자산으로 발행한다. 업로드한 바이트를 다시 읽고 검증한 후 기존 Git blob SHA를 조건으로 포인터를 교체한다. 이전 자산은 7일 유예 후 이 워크플로가 정리한다. 기능을 폐지하거나 장기간 작업을 중지할 때에는 이 기능의 자산과 포인터를 함께 정리한다. |

## 앱이 읽는 계약

- 포인터 경로는 `https://raw.githubusercontent.com/tyuio7777/hunt-briefing-feed/main/shorts/latest.json`이다. 필드는 `schema_version`, `asset` (`feed-<sha256>.json`), `sha256` (소문자 64자리), `updated_at` (UTC)이다.
- 본문은 `https://github.com/tyuio7777/hunt-briefing-feed/releases/download/briefing-shorts/{asset}`에서 받는다. 최상위 필드는 `schema_version`, `updated_at`, `channels`, `videos`다.
- 각 채널은 `source_type`, `channel_id`, `channel_handle`, `channel_name`, `limit`, `checked_at`을 갖는다. 아직 확인되지 않은 채널의 `checked_at`은 null일 수 있다.
- 영상별 필드는 `video_id`, `channel_id`, `channel_name`, `channel_handle`, `source_type`, `title`, `published_at`, `thumbnail_url`, `shorts_url`, `duration_seconds`, `embeddable`, `made_for_kids`, `updated_at`이다. 영상의 최초 게시일과 마지막 메타데이터 검증일을 구분한다.

## 검증 명령

저장소 루트, Python 3.11 이상에서 다음을 실행한다. 실제 쓰기 없는 실행은 서버 키가 환경변수에 주입된 상태에서 임시 경로로 결과를 출력한다.

```sh
python3 -m unittest discover -s tools/briefing_shorts -p 'test_*.py' -v
python3 tools/briefing_shorts/collect.py --previous /tmp/previous-shorts.json --output /tmp/verified-shorts.json
```

YouTube의 영상 상태, 아동용 확인 절차와 API 데이터 보존·표시 요구사항은 다음 공식 문서에서 확인할 수 있다.

- [동영상 리소스](https://developers.google.com/youtube/v3/docs/videos)
- [아동용 지정 확인](https://developers.google.com/youtube/data/guides/made_for_kids_status)
- [YouTube API 서비스 개발자 정책](https://developers.google.com/youtube/terms/developer-policies)
