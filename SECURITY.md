# Security Policy

## 공개 저장소 원칙

- 실제 `.env`, API 키, 운영 DB 접속정보, SSH 키와 개인식별정보를 커밋하지 않습니다.
- `.env.example`은 로컬 데모용 placeholder만 포함합니다. 공개 서버에서는 모든 기본 비밀번호를 교체해야 합니다.
- 오류 응답과 로그에는 SQL 연결 문자열, 자격증명, 내부 스택트레이스를 노출하지 않습니다.
- 사용자 질의 원문 대신 필요한 로그 지점에서 짧은 SHA-256 fingerprint를 사용합니다.
- API 요청 모델은 정의되지 않은 필드를 거절해 의도하지 않은 민감정보가 조용히 수집되지 않도록 합니다.

## 커밋 전 검사

```bash
python scripts/scan_sensitive_data.py
pytest -q tests/test_sensitive_file_scan.py
```

이 검사는 일반적인 토큰·키·이메일·한국 전화번호·주민등록번호 형식·개인 사용자 경로·공인 IP·RDS 호스트를 탐지합니다. 전용 secret scanner와 GitHub 보안 기능을 완전히 대체하지는 않습니다.

## 런타임 개인정보

React UI는 대화와 설정을 브라우저 `localStorage`의 `finance-chat-store` 키에 저장합니다. 공용 장치에서는 실제 거래내역이나 민감한 금융정보를 입력하지 말고, 사용 후 사이트 데이터를 삭제하십시오.

## 취약점 제보

실제 키·개인정보·공격용 민감 데이터를 공개 Issue에 게시하지 마십시오. GitHub 비공개 보안 제보 기능이 활성화되어 있다면 해당 경로를 사용하고, 그렇지 않다면 재현에 필요한 최소 정보만 마스킹해 관리자에게 전달하십시오.
