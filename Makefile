.PHONY: setup up down logs health

setup:
	@mkdir -p run agy-home/.gemini config && chmod 700 run agy-home agy-home/.gemini
	@if [ ! -f .env ]; then \
		cp .env.example .env && chmod 600 .env && \
		echo ".env creado (chmod 600). Configura AGY_BRIDGE_TOKEN, AGY_HOST_BIN y Telegram."; \
	else \
		echo ".env ya existe."; \
	fi
	@if [ ! -f config/system_prompt.txt ]; then \
		cp config/system_prompt.example.txt config/system_prompt.txt && chmod 600 config/system_prompt.txt && \
		echo "config/system_prompt.txt creado (chmod 600). Personalízalo fuera de Git."; \
	fi
	@if [ ! -f config/guardrails.txt ]; then \
		cp config/guardrails.example.txt config/guardrails.txt && chmod 600 config/guardrails.txt && \
		echo "config/guardrails.txt creado (chmod 600). Personalízalo fuera de Git."; \
	fi

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f --tail=100

health:
	@curl -fsS http://127.0.0.1:8088/api/health && echo ""
