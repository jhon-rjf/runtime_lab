# Runtime & Complexity Lab

Java/Python 코드를 실행하고 벽시계 시간·피크 메모리를 측정하며, 정적(휴리스틱/AST) 복잡도를 추정하는 간단한 웹 UI + 백엔드입니다. 함수/메서드별 프로파일은 포함하지 않고, 전체 실행 지표만 제공합니다.

## 실행
### 로컬
```bash
python3 -m py_compile server.py
node -c app.js
python3 server.py
# 브라우저: http://localhost:8000
```

### Docker
```bash
DOCKER_BUILDKIT=1 docker build -t runtime-lab .
docker run --rm -p 10001:10001 runtime-lab
# 브라우저: http://localhost:10001
```

격리/자원 제한이 필요하면:
```bash
docker run --rm -p 8000:8000 \
  --network none \
  --memory 512m --cpus 1 --pids-limit 128 \
  runtime-lab
```

## 주요 동작
- 언어 선택(Python/Java), 코드 입력, 입력 크기/반복 횟수/워밍업/타임아웃, Java 힙(-Xmx) 지정.
- 실제 실행 후 벽시계 시간(ms)과 피크 메모리(MB), stdout/stderr 표시.
- 정적 복잡도 추정: Python AST, Java 휴리스틱(루프/정렬/재귀/할당 패턴).
- 컨테이너 이미지에 OpenJDK 포함(default-jdk-headless).

## 주의
- 임의 코드 실행이므로 운영 환경에서는 컨테이너 격리와 네트워크 차단, 추가 자원 제한을 권장합니다.
- Java 힙을 컨테이너 메모리보다 크게 설정하면 JVM 초기화 실패가 발생할 수 있습니다. 컨테이너 메모리 대비 여유 있게 설정하세요.***

####
dev: github @jhon-rjf