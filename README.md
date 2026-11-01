# Распределённые системы — лабораторные работы

Автор: Киливник Андрей, группа SI-232.

| Лабораторная | Тема | Папка |
|---|---|---|
| №1 | Собственная RAG-система по книгам о Шерлоке Холмсе: grabber, chunking, эмбеддинги, гибридный поиск, reranker, LLM, оценка | [lab1](lab1/README.md) |
| №2 | Микросервисный онлайн-магазин: 6 сервисов, API Gateway, PostgreSQL, RabbitMQ, Redis, docker compose | [lab2](lab2/README.md) |
| №3 | Docker и Kubernetes: оптимизированные образы, манифесты, ConfigMap/Secret, health checks, масштабирование в Minikube | [lab3](lab3/README.md) |

Код лабораторной №3 — это сервисы лабораторной №2: Dockerfile'ы лежат рядом с кодом в `lab2/`, манифесты
Kubernetes и скрипты развёртывания — в `lab3/`.

Секреты в репозиторий не попадают: `.env` и `lab3/k8s/secrets/secrets.env` исключены, в Git только шаблоны.
