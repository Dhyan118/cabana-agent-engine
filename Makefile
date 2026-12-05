.PHONY: up seed smoke evals test lint logs down reset reembed user

up:        ## build and start api, 2 workers, postgres, redis
	docker compose up --build -d
seed:      ## 15 fictional roles + 3 sample engineers
	docker compose exec api python seed/seed.py --engineers
smoke:     ## end-to-end check; add GITHUB=<user> to also test a real profile
	docker compose exec api python scripts/smoke_test.py $(if $(GITHUB),--github $(GITHUB),)
evals:     ## writes evals/report.md (shown on the Evals page)
	docker compose exec api python evals/run_evals.py
user:      ## add a sign-in account: make user EMAIL=you@company.com (prompts for a password)
	docker compose exec api python -m app.users create $(EMAIL)
reembed:   ## after changing EMBEDDING_PROVIDER
	docker compose exec api python -m app.reembed
logs:      ## structured worker logs
	docker compose logs -f worker
test:      ## unit + API tests (needs local Postgres with pgvector)
	pytest
lint:
	ruff check .
down:
	docker compose down
reset:     ## wipe the database volume
	docker compose down -v
