.PHONY: setup up down logs check
setup:
	python3 scripts/bootstrap.py
up:
	docker compose up -d --build
down:
	docker compose down
logs:
	docker compose logs -f backend worker quantum frontend
check:
	python3 -m pytest tests -q
	python3 scripts/doctor.py
