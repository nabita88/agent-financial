## 변경 내용

- 

## 검증

- [ ] `python scripts/scan_sensitive_data.py`
- [ ] `pytest -q`
- [ ] `pytest -q --run-integration`
- [ ] `cd frontend && npm run build`
- [ ] `.env`, 키, 로그, DB 파일, 빌드 산출물을 포함하지 않음

## 라우팅·파서 영향

- [ ] 날짜·종목·수치·비교 조건 보존을 확인함
- [ ] 새 동작에 회귀 테스트를 추가함
