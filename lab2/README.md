# Лабораторная работа №2. Микросервисный онлайн-магазин

Backend онлайн-магазина из **6 независимых микросервисов** и **API Gateway**:
- покупатель регистрируется, смотрит каталог, оформляет и оплачивает заказ, получает письма;
- администратор управляет товарами и отгружает заказы.

У каждого сервиса своя ответственность, свой API, своя база данных, своя конфигурация, логи и обработка ошибок, и
каждый запускается отдельно. Сервисы общаются синхронно (REST) и асинхронно (события через RabbitMQ).

**Стек:** Python 3.12 + FastAPI · PostgreSQL 16 (база на сервис) · RabbitMQ 3.13 · Redis 7 · Docker Compose.

## Быстрый старт

Нужен только [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
docker compose up -d --build        # первый раз ~3–5 мин (скачиваются образы); дальше ~30 с
docker compose ps                   # все сервисы должны быть healthy
python scripts/demo.py              # сценарий покупки по шагам (только стандартная библиотека Python)
```

| Что | Адрес |
|---|---|
| **Витрина магазина (UI)** | **http://localhost:3000** — каталог, корзина, заказ, оплата, уведомления, админка |
| API (единая точка входа) | http://localhost:8000 |
| **Swagger UI всех сервисов** | **http://localhost:8000/docs** (сервис выбирается в списке справа вверху) |
| Состояние всех сервисов | http://localhost:8000/api/status |
| RabbitMQ: очереди, сообщения, DLQ | http://localhost:15672 (логин `shop` / `shop_pass`) |
| Mailpit: письма магазина | http://localhost:8025 |

Витрина (`frontend/`, nginx + чистый JS) — не микросервис: по заданию UI не засчитывается. Она обращается только к
API Gateway (`/api/*` проксируется на gateway) и показывает, что происходит внутри: ожидание событий
(«платёж создаётся…», «ждём payment.succeeded…»), коды ошибок с `request_id`, состояние сервисов внизу страницы.

Администратор создаётся при первом запуске: `admin@example.com` / `Admin123!` (меняется в `.env`, см. `.env.example`).
Каталог заполняется 11 демо-товарами.

```bash
docker compose logs -f order-service      # JSON-логи сервиса
docker compose down                       # остановить (данные сохраняются в volume)
docker compose down -v                    # остановить и удалить данные
```

## Архитектура

```mermaid
flowchart LR
    C([Браузер]) --> F[frontend<br/>nginx :3000] --> G[API Gateway<br/>routing · JWT · rate limit<br/>aggregation · logging]
    G --> A[auth-service]
    G --> U[user-service]
    G --> P[product-service]
    G --> O[order-service]
    G --> Pay[payment-service]
    G --> N[notification-service]
    G -.rate limit.-> R[(Redis)]
    O -- REST: адрес --> U
    O -- REST: резерв товара --> P
    Pay -- REST: заказ --> O
    A --> DA[(auth_db)]
    U --> DU[(user_db)]
    P --> DP[(product_db)]
    O --> DO[(order_db)]
    Pay --> DPay[(payment_db)]
    N --> DN[(notification_db)]
    A & U & P & O & Pay -- события --> MQ{{RabbitMQ<br/>shop.events}}
    MQ -- события --> U & P & O & Pay & N
    N -- SMTP --> M[Mailpit]
```

| Сервис | Ответственность | API | Публикует | Подписан на |
|---|---|---|---|---|
| **auth-service** | учётные записи, пароли, JWT, роли | `/api/auth/*` | `user.registered` | — |
| **user-service** | профили, адреса доставки | `/api/users/*` | `user.profile_updated` | `user.registered` |
| **product-service** | каталог, цены, остатки, резервы | `/api/products/*`, `/api/categories` | `product.price_changed` | `order.cancelled`, `order.paid` |
| **order-service** | оформление и жизненный цикл заказа | `/api/orders/*` | `order.created/paid/cancelled/shipped/delivered` | `payment.succeeded`, `payment.failed` |
| **payment-service** | оплата через платёжного провайдера (имитация) | `/api/payments/*` | `payment.succeeded`, `payment.failed` | `order.created`, `order.cancelled` |
| **notification-service** | email-уведомления | `/api/notifications` | — | 8 типов событий |
| **API Gateway** | routing, аутентификация, rate limiting, агрегация, логи, единая документация | всё `/api/*` | — | — |

Подробно — почему границы именно такие, сценарий покупки (saga), что будет при отказе каждого компонента:
[**docs/architecture.md**](docs/architecture.md). Все события и их данные: [docs/events.md](docs/events.md).

### Взаимодействие сервисов

**Синхронно (REST, внутренние эндпоинты `/internal/*`).** Используется, когда ответ нужен, чтобы продолжить:
- order → user: адрес доставки;
- order → product: резерв товара «всё или ничего»;
- payment → order: запасной путь.

Свойства клиента сервис → сервис:
- таймаут 5 с;
- повторы только для GET;
- `X-Request-ID` передаётся дальше;
- ошибки соседа переводятся в 502/503/504.

**Асинхронно (RabbitMQ, topic exchange).** Используется, чтобы сообщить о факте:
- регистрация → профиль и письмо;
- заказ → платёж и письмо;
- оплата → статус заказа;
- отмена → возврат товара на склад.

Надёжность событий:
- **transactional outbox**: событие сохраняется в одной транзакции с данными и не теряется, если брокер лежит;
- **идемпотентные потребители**: повторное событие не обрабатывается дважды;
- **ретраи + dead-letter очередь** для событий, которые не удалось обработать.

### База данных: database per service

Один сервер PostgreSQL, **6 отдельных баз**: `auth_db`, `user_db`, `product_db`, `order_db`, `payment_db`,
`notification_db`. У каждой базы свой пользователь Postgres, а подключение к чужим базам запрещено
(`infrastructure/postgres/01-create-databases.sh`). Сервис не может прочитать чужие таблицы, данные других
сервисов он получает через API или из событий.

Сервер один по одной причине: экономия ресурсов ноутбука. Любую базу можно вынести на отдельный сервер, сменив
только `DATABASE_URL` сервиса.

## Основные endpoint'ы

Полный список (≈50 эндпоинтов, с уровнем доступа): [**docs/api.md**](docs/api.md). Интерактивно: http://localhost:8000/docs.

```
POST  /api/auth/register                 регистрация
POST  /api/auth/login                    вход → access (JWT, 15 мин) + refresh
POST  /api/auth/refresh                  новая пара токенов
GET   /api/users/me                      мой профиль
PATCH /api/users/me                      имя, телефон, адрес доставки

GET   /api/products?search=&category=&min_price=&max_price=&in_stock=&limit=&offset=
GET   /api/products/{id}
POST  /api/products                      (admin)
PATCH /api/products/{id}                 (admin) цена, остаток, …

POST  /api/orders                        {"items":[{"product_id":"…","quantity":2}]}
GET   /api/orders                        мои заказы (admin: ?all=true)
GET   /api/orders/{id}
POST  /api/orders/{id}/cancel
PATCH /api/orders/{id}/status            (admin) shipped / delivered
GET   /api/orders/{id}/summary           агрегация в gateway: заказ + платёж

GET   /api/payments/{order_id}
POST  /api/payments/{order_id}/pay       {"card_token":"tok_visa"}   (tok_declined, tok_insufficient_funds, tok_timeout)
GET   /api/notifications                 мои уведомления

GET   /health   GET /ready               у каждого сервиса и gateway
GET   /api/status                        готовность всех сервисов
```

## Configuration

Вся конфигурация передаётся через переменные окружения (принцип 12-factor). В каждом сервисе она описана в
`app/config.py` классом pydantic-settings: там типы и безопасные значения по умолчанию для локального запуска.
Значения задаются в `docker-compose.yml`, секреты — в `.env` (шаблон — `.env.example`). В Kubernetes те же
переменные приходят из ConfigMap и Secret (lab3). Код и образы при этом не меняются.

| Переменная | Где | Назначение |
|---|---|---|
| `DATABASE_URL` | все сервисы | своя база сервиса (`postgresql+asyncpg://<svc>_svc:<пароль>@postgres:5432/<svc>_db`) |
| `BROKER`, `RABBITMQ_URL` | все сервисы | брокер событий (`rabbitmq`; `redis` — Redis Streams для запуска без Docker) |
| `AUTH_URL` | все сервисы | откуда брать публичный ключ JWT |
| `USER_SERVICE_URL`, `PRODUCT_SERVICE_URL`, `ORDER_SERVICE_URL` | order, payment | адреса соседей для REST |
| `INTERNAL_TOKEN` | все сервисы | секрет для `/internal/*` |
| `LOG_LEVEL` | все | уровень логов |
| `DB_CONNECT_RETRIES`, `BROKER_CONNECT_RETRIES` | все | сколько ждать БД и брокер при старте |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | auth | администратор, создаётся при первом запуске |
| `SMTP_HOST`, `SMTP_PORT` | notification | почтовый сервер (Mailpit); пусто — письма только в лог и БД |
| `PROVIDER_LATENCY_MS`, `PROVIDER_TIMEOUT_S`, `MAX_AMOUNT` | payment | имитация платёжного провайдера |
| `REDIS_URL`, `RATE_LIMIT_PER_MINUTE`, `AUTH_RATE_LIMIT_PER_MINUTE` | gateway | rate limiting |

## Примеры использования

```bash
# регистрация и вход
curl -X POST localhost:8000/api/auth/register -H "Content-Type: application/json" \
     -d '{"email":"ann@example.com","password":"Secret123!","full_name":"Ann"}'
TOKEN=$(curl -s -X POST localhost:8000/api/auth/login -H "Content-Type: application/json" \
     -d '{"email":"ann@example.com","password":"Secret123!"}' | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

# адрес доставки, каталог, заказ, оплата
curl -X PATCH localhost:8000/api/users/me -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"address":{"country":"Moldova","city":"Chisinau","street":"Stefan cel Mare 1"}}'
curl "localhost:8000/api/products?category=books&max_price=500"
curl -X POST localhost:8000/api/orders -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"items":[{"product_id":"<id из каталога>","quantity":2}]}'
curl -X POST localhost:8000/api/payments/<order_id>/pay -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" -d '{"card_token":"tok_visa"}'
curl localhost:8000/api/orders/<order_id>/summary -H "Authorization: Bearer $TOKEN"     # заказ + платёж
```

Удобнее всего — **витрина** http://localhost:3000, **Swagger** http://localhost:8000/docs или `python scripts/demo.py`
(весь сценарий покупки по шагам, включая отказ оплаты и возврат товара на склад).

## Обязательные требования — где реализованы

| Требование | Реализация |
|---|---|
| 5–6+ backend-микросервисов | 6 сервисов в `services/` + gateway; у каждого свой Dockerfile, конфигурация и БД |
| REST API | FastAPI, валидация запросов Pydantic, коды 201/204/400/401/402/403/404/409/429/5xx |
| Взаимодействие сервисов | REST (`shop_common/http.py`) + RabbitMQ (`shop_common/events.py`), outbox/inbox (`shop_common/outbox.py`) |
| База данных | PostgreSQL, своя база и пользователь на сервис, SQLAlchemy 2 (async) |
| Обработка ошибок | единый формат `{"error": {code, message, request_id, details}}`, без stack trace (`shop_common/errors.py`); таймауты, недоступность соседей, ошибки БД |
| Logging | JSON: `timestamp, service, level, request_id, message` + поля; `X-Request-ID` через все сервисы и события (`shop_common/logs.py`) |
| Configuration management | переменные окружения + pydantic-settings (`app/config.py` каждого сервиса), секреты в `.env` |
| Authentication / authorization | JWT RS256 (auth-service подписывает, остальные проверяют публичным ключом), refresh-токены, роли customer/admin, проверка владельца |
| Документация API | OpenAPI/Swagger у каждого сервиса + общий Swagger UI в gateway, `docs/api.md`, `docs/openapi/*.json` |
| Health check | `/health` (liveness), `/ready` (БД, брокер, зависимости), healthcheck в docker-compose |
| API Gateway | routing, authentication, rate limiting (Redis), aggregation, logging (`gateway/app/main.py`) |

Пример строки лога (одна строка JSON):

```json
{"timestamp": "2026-11-17T10:18:47.639+00:00", "service": "order-service", "level": "INFO",
 "request_id": "2ddb17a467394bbfad6c38bbc4dddc60", "logger": "orders", "message": "order created",
 "user_id": "dd9481f1-…", "order_id": "8437b615-…", "total": "457.00"}
```

## Технологический стек и почему он

| Компонент | Выбор | Почему | Рассматривали |
|---|---|---|---|
| Язык / фреймворк | **Python 3.12 + FastAPI** | async из коробки (много сетевых вызовов между сервисами); OpenAPI/Swagger генерируется из кода; валидация через Pydantic; мало шаблонного кода | Spring Boot: сильнее экосистема, но тяжелее образы (~300 МБ JVM на сервис × 7) и дольше старт; Go: быстрее, но больше ручного кода |
| БД | **PostgreSQL 16** | транзакции (нужны для резерва остатков и outbox), `SELECT … FOR UPDATE` против гонок, JSON-поля, надёжность | MongoDB: нет нужды в гибкой схеме, а транзакции и блокировки строк важны; MySQL: возможен, но Postgres богаче |
| ORM | **SQLAlchemy 2 (async) + asyncpg** | стандарт для Python, асинхронный драйвер, тот же код работает с SQLite в тестах | — |
| Брокер | **RabbitMQ** | маршрутизация по типу события (topic exchange), очередь на подписчика, ack, dead-letter очереди, веб-интерфейс — всё, что нужно для доменных событий | Kafka: для потоков в сотни тысяч сообщений/с и хранения истории, здесь избыточна (ZooKeeper/KRaft, сложнее эксплуатация); NATS: проще, но без DLQ из коробки |
| Кэш / счётчики | **Redis** | атомарные счётчики с TTL для rate limiting, общие для всех экземпляров gateway | счётчики в памяти gateway — не работают при нескольких экземплярах |
| Аутентификация | **JWT RS256** | асимметричная подпись: проверять может любой сервис, выпускать — только auth-service | HS256 с общим секретом — компрометация любого сервиса позволила бы подделывать токены |
| Почта | **Mailpit** | тестовый SMTP-сервер с веб-интерфейсом — письма видны, но никуда не уходят | — |
| Запуск | **Docker Compose** | вся система одной командой, healthcheck'и и порядок старта | Kubernetes — в лабораторной №3 (`../lab3`) |

Общий инфраструктурный код (логи, ошибки, JWT, события, outbox, HTTP-клиент, health) вынесен в библиотеку
`libs/shop_common`. Её, как обычный pip-пакет, ставит в образ каждый сервис. Бизнес-логики в ней нет, сервисы друг
от друга не зависят.

## Тестирование

**82 теста.** Все прогнаны.

- **65 unit/интеграционных** тестов по сервисам: `libs/shop_common`, 6 сервисов, gateway. Каждый сервис тестируется
  изолированно: SQLite вместо Postgres, in-memory шина вместо RabbitMQ, моки HTTP (respx) вместо соседних сервисов,
  тестовые JWT.
- **17 сквозных (e2e)** через gateway на поднятой системе (`tests/e2e`): регистрация, валидация, токены и их ротация,
  права admin, каталог, нет адреса, нет товара, успешная покупка с письмами, отказ оплаты с возвратом товара
  на склад, отмена, таймаут провайдера, чужой заказ, rate limiting.

```bash
pip install -r requirements-dev.txt
python scripts/run_tests.py             # unit-тесты всех сервисов
python scripts/run_tests.py --e2e       # + e2e (после docker compose up)
```

Без Docker систему можно запустить процессами (нужны локальные PostgreSQL и Redis; брокер — Redis Streams):
`python scripts/run_local.py`.

## Структура проекта

```
lab2/
├── README.md, docker-compose.yml, .env.example, requirements-dev.txt
├── services/
│   ├── auth-service/            app/{main,config,models,schemas,routes,crypto}.py, tests/, Dockerfile
│   ├── user-service/            app/…, tests/, Dockerfile
│   ├── product-service/         app/…, tests/, Dockerfile
│   ├── order-service/           app/…, tests/, Dockerfile
│   ├── payment-service/         app/… (+ provider.py — имитация платёжного провайдера), tests/, Dockerfile
│   └── notification-service/    app/… (+ mailer.py, templates.py), tests/, Dockerfile
├── gateway/                     app/{main,config,ratelimit}.py, tests/, Dockerfile
├── frontend/                    витрина: index.html, app.js, styles.css, nginx.conf, Dockerfile
├── libs/shop_common/            общая библиотека: app, config, logs, errors, security, events, outbox, http, db
├── infrastructure/postgres/     создание баз и пользователей (database per service)
├── tests/e2e/                   сквозные тесты через gateway
├── scripts/                     demo.py, run_tests.py, run_local.py
└── docs/                        architecture.md, events.md, api.md, openapi/*.json
```

## Выводы

- Онлайн-магазин разделён на 6 сервисов по бизнес-возможностям. У каждого своя база, свой API и своя конфигурация,
  каждый запускается и масштабируется независимо.
- Синхронный REST используется только там, где без ответа нельзя продолжить (адрес, резерв товара). Остальное
  взаимодействие идёт через события RabbitMQ. Поэтому падение notification- или payment-service не мешает
  оформлять заказы.
- Согласованность данных без распределённых транзакций обеспечена так:
  - saga — компенсации (отмена заказа → возврат товара на склад);
  - transactional outbox — события не теряются;
  - идемпотентные потребители — повторные события не обрабатываются дважды.
- Сквозные требования решены одинаково для всех сервисов через общую библиотеку:
  - единый формат ошибок;
  - JSON-логи с `request_id` через все сервисы и события;
  - JWT RS256;
  - health и readiness.
- Цена микросервисов — сложность. Вместо одного процесса нужно запускать 12 контейнеров, данные согласованы не
  мгновенно (eventual consistency), отлаживать без трассировки трудно. Для магазина такого размера монолит был бы
  проще. Микросервисы оправданы, когда части системы развивают разные команды и масштабируют независимо.

## Ограничения

- Схема БД создаётся при старте (`create_all`), миграций Alembic нет.
- Платёжный провайдер и почта имитируются.
- Нет distributed tracing (OpenTelemetry/Jaeger) и метрик (Prometheus). Трассировка сделана через `request_id` в логах.
- Все сервисы и gateway запускаются в одном экземпляре. Горизонтальное масштабирование поддерживается: состояние
  хранится в БД и Redis, конкурирующие потребители читают из одной очереди. Но в compose оно не настроено.
