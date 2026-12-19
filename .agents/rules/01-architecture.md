\---

trigger: always\_on

description: "MarketArchive v0.1 폴더 구조, 오프라인 영구 사용, 기준선 보호 원칙"

\---



\# MarketArchive v0.1 아키텍처 규칙



1\. 프로젝트 루트는 C:\\MarketArchive 이며 모든 경로는 상대경로 또는 루트 기준으로 다룬다.

2\. 외부 서버 의존성을 추가하지 않는다. 차트·슬라이드 JS/CSS는 CDN 링크를 쓰지 않고 dashboard/vendor/ 의 로컬 파일만 참조한다.

3\. dashboard/v0.1/ 은 잠금 기준선이므로 절대 수정·삭제하지 않는다. 모든 UI 수정은 dashboard/current/ 에서만 수행한다.

4\. 모든 화면은 한글 중심 표기와 모바일(360\~430px) 가독성을 기본으로 설계한다.

5\. Python 실행은 항상 프로젝트 루트의 .\\.venv\\Scripts\\python.exe 를 사용한다.

